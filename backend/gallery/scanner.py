"""Analyse des dossiers : crée albums et médias en base. Ne modifie jamais les originaux."""
import datetime as dt
import hashlib
import json
import logging
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from django.conf import settings
from django.db import models
from django.utils import timezone

from . import thumbs
from .models import Album, Issue, Job, Media, Place, Setting
from .util import (DIRECT_CODECS, IGNORED_EXT, MANUAL_GPS, PHOTO_EXT, TOLERANCE_DAYS, TZ, VIDEO_EXT,
                   build_search_text, get_setting, norm, parse_filename_datetime, parse_folder_name)

log = logging.getLogger("gallery")
MARKER = ".gallery-root"
PLACES_FILE = ".gallery/places.json"
MEDIA_GPS_FILE = ".gallery/media-gps.json"


class Cancelled(Exception):
    pass


def root():
    return Path(settings.PHOTOS_ROOT)


# --- Lecture des métadonnées --------------------------------------------------------------------------
_EXIF_TAGS = ["-DateTimeOriginal", "-OffsetTimeOriginal", "-CreateDate", "-GPSLatitude#", "-GPSLongitude#",
              "-ImageWidth#", "-ImageHeight#", "-Orientation#", "-Make", "-Model", "-LensModel", "-FNumber#",
              "-ExposureTime#", "-ISO#", "-FocalLength#", "-FocalLengthIn35mmFormat#", "-FilmMode", "-FilmSimulation"]


def exiftool_batch(paths):
    """Une seule invocation d'exiftool pour tout un lot (rapide, même avec des milliers de fichiers)."""
    if not paths:
        return {}
    cmd = ["exiftool", "-json", "-q", "-m", "-charset", "filename=utf8", "-charset", "exif=utf8", *_EXIF_TAGS, "-@", "-"]
    r = subprocess.run(cmd, input="\n".join(paths), capture_output=True, text=True, encoding="utf-8", timeout=600)
    try:
        return {m["SourceFile"]: m for m in json.loads(r.stdout or "[]")}
    except (ValueError, KeyError):
        return {}


def parse_exif_dt(s, offset=None):
    m = re.match(r"(\d{4}):(\d\d):(\d\d)[ T](\d\d):(\d\d):(\d\d)", s) if isinstance(s, str) else None
    if not m:
        return None
    try:
        y, mo, d, H, M, S = (int(x) for x in m.groups())
        if y < 1990:
            return None
        naive = dt.datetime(y, mo, d, H, M, S)
    except ValueError:
        return None
    tz = TZ
    o = re.match(r"^([+-])(\d\d):(\d\d)$", offset) if isinstance(offset, str) else None
    if o:
        delta = dt.timedelta(hours=int(o[2]), minutes=int(o[3]))
        tz = dt.timezone(-delta if o[1] == "-" else delta)
    return naive.replace(tzinfo=tz)


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def photo_meta(m):
    lat, lon = _num(m.get("GPSLatitude")), _num(m.get("GPSLongitude"))
    if lat is None or lon is None or (lat == 0 and lon == 0) or abs(lat) > 90 or abs(lon) > 180:
        lat = lon = None
    w, h, o = _num(m.get("ImageWidth")), _num(m.get("ImageHeight")), m.get("Orientation")
    if o in (5, 6, 7, 8):
        w, h = h, w
    cam = " ".join(dict.fromkeys(str(m.get(k)) for k in ("Make", "Model") if m.get(k))).strip()
    film = m.get("FilmSimulation") or m.get("FilmMode")
    exif = {k: v for k, v in {"camera": cam, "lens": m.get("LensModel"), "f": _num(m.get("FNumber")),
            "t": _num(m.get("ExposureTime")), "iso": _num(m.get("ISO")), "mm": _num(m.get("FocalLength")),
            "mm35": _num(m.get("FocalLengthIn35mmFormat")), "film": film if isinstance(film, str) else None}.items()
            if v not in (None, "", 0)}
    return {"taken": parse_exif_dt(m.get("DateTimeOriginal") or m.get("CreateDate"), m.get("OffsetTimeOriginal")),
            "lat": lat, "lon": lon, "w": int(w) if w else None, "h": int(h) if h else None, "exif": exif,
            "codec": "", "duration": None}


_ISO6709 = re.compile(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)")


def video_meta(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                       capture_output=True, text=True, timeout=120)
    j = json.loads(r.stdout or "{}")
    streams, fmt = j.get("streams", []), j.get("format", {})
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v:
        raise ValueError("aucun flux vidéo")
    tags = {**(v.get("tags") or {}), **(fmt.get("tags") or {})}
    taken = None
    for key in ("com.apple.quicktime.creationdate", "creation_time"):
        s = tags.get(key)
        if s:
            try:
                d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
                if d.tzinfo is None:
                    d = d.replace(tzinfo=dt.timezone.utc)
                if d.year >= 1990:
                    taken = d
                    break
            except ValueError:
                pass
    lat = lon = None
    loc = tags.get("location") or tags.get("com.apple.quicktime.location.ISO6709")
    mm = _ISO6709.match(loc) if loc else None
    if mm:
        lat, lon = float(mm[1]), float(mm[2])
        if (lat == 0 and lon == 0) or abs(lat) > 90 or abs(lon) > 180:
            lat = lon = None
    rot = tags.get("rotate")
    for sd in v.get("side_data_list", []) or []:
        rot = sd.get("rotation", rot)
    w, h = v.get("width"), v.get("height")
    try:
        if abs(int(float(rot or 0))) % 180 == 90:
            w, h = h, w
    except ValueError:
        pass
    try:
        dur = float(fmt.get("duration") or v.get("duration") or 0) or None
    except ValueError:
        dur = None
    return {"taken": taken, "lat": lat, "lon": lon, "w": w, "h": h, "exif": {}, "codec": v.get("codec_name", ""),
            "duration": dur}


def fingerprint(path, size):
    with open(path, "rb") as f:
        return hashlib.sha1(str(size).encode() + f.read(65536)).hexdigest()


def _gap_days(day, start, end):
    """Écart en jours entre une date et le séjour [start, end]. Zéro si la date tombe dedans :
    un dossier « 2026-11-15~18 » accepte sans discuter les photos des quatre jours."""
    if day < start:
        return (start - day).days
    return (day - end).days if day > end else 0


def resolve_date(album, meta_taken, meta_source, name, mtime):
    """Règle reprise de l'ancien site : la date EXIF l'emporte si elle est proche de celle du dossier,
    sinon on garde la date du dossier (appareil mal réglé, photos recopiées)."""
    folder = album.date
    end = album.date_end if album.date_end and folder and album.date_end >= folder else folder
    if meta_taken:
        if folder and _gap_days(meta_taken.astimezone(TZ).date(), folder, end) > TOLERANCE_DAYS.get(album.date_precision, 30):
            return dt.datetime.combine(folder, dt.time(12), tzinfo=TZ), "folder"
        return meta_taken, meta_source
    d = parse_filename_datetime(name)
    if d:
        return d, "name"
    if folder:
        return dt.datetime.combine(folder, dt.time(12), tzinfo=TZ), "folder"
    return dt.datetime.fromtimestamp(mtime, tz=TZ), "file"


_FIELDS = ["name", "size", "mtime", "fingerprint", "taken_at", "day", "date_source", "lat", "lon", "gps_source", "width",
           "height", "duration", "codec", "exif", "search_text", "thumb_status", "web_status"]


def fields_for(e, meta):
    album = e["album"]
    taken, src = resolve_date(album, meta["taken"], "exif" if e["kind"] == "P" else "video", e["name"], e["mtime"])
    lat, lon, gsrc = meta["lat"], meta["lon"], "file" if meta["lat"] is not None else ""
    ancien = e.get("existing")
    if ancien is not None and ancien.gps_source == MANUAL_GPS and ancien.lat is not None:
        # position posée à la main depuis la visionneuse : ni une retouche du fichier ni un rescan ne l'efface
        lat, lon, gsrc = ancien.lat, ancien.lon, MANUAL_GPS
    elif lat is None and album.place_id and album.place.status == Place.OK:
        lat, lon, gsrc = album.place.lat, album.place.lon, "folder"
    f = dict(name=e["name"], size=e["size"], mtime=e["mtime"], fingerprint=e["fp"], taken_at=taken, day=taken.astimezone(TZ).date(), date_source=src,
             lat=lat, lon=lon, gps_source=gsrc, width=meta["w"], height=meta["h"], duration=meta["duration"],
             codec=meta["codec"], exif=meta["exif"], thumb_status=0,
             web_status=1 if e["kind"] == "V" and meta["codec"] and meta["codec"] not in DIRECT_CODECS else 0)
    return f


def _safe_video_meta(path):
    try:
        return video_meta(path)
    except Exception as exc:  # noqa
        return exc


def index_batch(entries):
    """entries : dicts (abs, rel, name, size, mtime, kind, album, existing). Écrit en base, renvoie (nouveaux, erreurs)."""
    photos = [e for e in entries if e["kind"] == "P"]
    videos = [e for e in entries if e["kind"] == "V"]
    pm = exiftool_batch([e["abs"] for e in photos])
    with ThreadPoolExecutor(3) as ex:
        vm = list(ex.map(_safe_video_meta, [e["abs"] for e in videos]))
    metas = {e["abs"]: photo_meta(pm.get(e["abs"], {})) for e in photos}
    errors = 0
    for e, m in zip(videos, vm):
        if isinstance(m, Exception):
            Issue.objects.create(kind="video", path=e["rel"], message=f"lecture impossible : {m}")
            errors += 1
            m = {"taken": None, "lat": None, "lon": None, "w": None, "h": None, "exif": {}, "codec": "", "duration": None}
        metas[e["abs"]] = m
    for e in photos:
        if e["abs"] not in pm:
            Issue.objects.create(kind="exif", path=e["rel"], message="métadonnées illisibles (fichier ajouté sans EXIF)")
            errors += 1
    new, upd = [], []
    for e in entries:
        try:
            e["fp"] = fingerprint(e["abs"], e["size"])
        except OSError:
            e["fp"] = ""
        f = fields_for(e, metas[e["abs"]])
        f["search_text"] = build_search_text(Media(name=e["name"], description=e["existing"].description if e["existing"] else ""), e["album"])
        if e["existing"]:
            for k, v in f.items():
                setattr(e["existing"], k, v)
            thumbs.delete_derived(e["existing"].id)
            upd.append(e["existing"])
        else:
            new.append(Media(album=e["album"], rel_path=e["rel"], kind=e["kind"], **f))
    if new:
        Media.objects.bulk_create(new, ignore_conflicts=True)
    if upd:
        Media.objects.bulk_update(upd, _FIELDS)
    return len(new), len(upd), errors


def classify(name):
    ext = os.path.splitext(name)[1].lower()
    if ext in PHOTO_EXT: return "P", ext
    if ext in VIDEO_EXT: return "V", ext
    return None, ext


def is_temp(name):
    n = name.lower()
    return n.startswith((".", "~syncthing~")) or n.endswith((".tmp", ".part", ".crdownload")) or ".syncthing." in n


# --- Albums ---------------------------------------------------------------------------------------------
class Albums:
    """Cache des albums + création à la volée (avec héritage des droits et du lieu du parent)."""
    def __init__(self):
        self.by_path = {a.rel_path: a for a in Album.objects.select_related("place", "parent")}

    @staticmethod
    def derive(album):
        """Date et texte de lieu déduits du nom du dossier. Seuls les dossiers DATÉS (« 1990-05-29 Biscarosse ») ou
        contenant une virgule (« Annecy, France ») sont cherchés sur la carte. Les autres (« Costa », « Ecole »,
        « Plans »…) sont des dossiers de classement : ils n'ont pas de lieu propre et ne sont jamais « à localiser »."""
        fn = parse_folder_name(album.name)
        album.date, album.date_precision, album.date_end = fn.date, fn.precision, fn.date_end
        if not album.place_manual:
            album.place_query = fn.text if fn.text and (fn.date or "," in fn.text) else ""

    @staticmethod
    def ensure_place(album, parent):
        """Lieu propre si le dossier a un texte de lieu ; sinon il hérite de son parent (s'il en a un)."""
        q = album.place_query
        if album.no_place:
            album.place = None
        elif q:
            album.place, _ = Place.objects.get_or_create(key=norm(q), defaults={"label": q})
        else:
            album.place = parent.place if parent else None

    def ensure(self, rel, kind="album"):
        if rel in self.by_path:
            return self.by_path[rel]
        parent = None
        if kind == "album" and rel.count("/") > 1:
            parent = self.ensure(rel.rsplit("/", 1)[0])
        name = rel.rsplit("/", 1)[-1]
        a = Album(rel_path=rel, name=name, kind=kind, parent=parent)
        if kind == "phone":
            from django.contrib.auth import get_user_model
            a.owner = get_user_model().objects.filter(username__iexact=name).first()
        else:
            self.derive(a)
            if parent:
                a.restricted = parent.restricted  # « non localisé » ne se transmet PAS aux sous-dossiers
            self.ensure_place(a, parent)
        a.save()
        if parent and parent.restricted:
            a.allowed_users.set(parent.allowed_users.all())
        self.by_path[rel] = a
        return a


def load_places_file():
    """Réinjecte les lieux corrigés à la main (sauvegardés à côté des photos), utile après un rescan complet."""
    p = root() / PLACES_FILE
    try:
        for it in json.loads(p.read_text("utf-8")):
            Place.objects.update_or_create(key=it["key"], defaults={"label": it["label"], "display_name": it.get("display_name", ""),
                                           "lat": it["lat"], "lon": it["lon"], "status": Place.OK, "manual": True})
    except (OSError, ValueError, KeyError):
        pass


def export_places_file():
    items = [{"key": p.key, "label": p.label, "display_name": p.display_name, "lat": p.lat, "lon": p.lon}
             for p in Place.objects.filter(manual=True, status=Place.OK)]
    p = root() / PLACES_FILE
    try:
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps(items, ensure_ascii=False, indent=1), "utf-8")
    except OSError as exc:
        log.warning("export des lieux impossible : %s", exc)


def _auto_cover_id(rel_path):
    """La photo du milieu du sous-arbre, dans l'ordre chronologique ; les vidéos seulement s'il n'y a
    aucune photo. La première photo d'un dossier est souvent un essai ou une photo ratée."""
    base = Media.objects.filter(rel_path__startswith=rel_path + "/")
    for qs in (base.filter(kind=Media.PHOTO), base):
        n = qs.count()
        if n:
            return qs.order_by("taken_at", "id").values_list("id", flat=True)[n // 2:n // 2 + 1].first()
    return None


def refresh_album_stats(paths=None):
    """Range dans chaque dossier le nombre de médias de son sous-arbre et sa couverture automatique.

    Sans `paths`, passe sur tous les dossiers. Avec, seulement sur ceux-là et leurs ancêtres — ce qui suffit
    après une analyse, où presque rien n'a bougé. Renvoie le nombre de dossiers modifiés."""
    albums = list(Album.objects.all().only("id", "rel_path", "name", "media_count", "cover_auto_id",
                                           "search_text"))
    directs = {r["album_id"]: r["n"] for r in Media.objects.values("album_id").annotate(n=models.Count("id"))}
    connus = {a.rel_path for a in albums}

    totaux = {}
    for a in albums:
        n = directs.get(a.id, 0)
        if not n:
            continue
        chemin = a.rel_path
        totaux[chemin] = totaux.get(chemin, 0) + n
        while "/" in chemin:                      # le compte remonte jusqu'à la racine
            chemin = chemin.rsplit("/", 1)[0]
            if chemin in connus:
                totaux[chemin] = totaux.get(chemin, 0) + n

    vises = None
    if paths is not None:
        vises = set()
        for rel in paths:
            vises.add(rel)
            while "/" in rel:
                rel = rel.rsplit("/", 1)[0]
                vises.add(rel)

    noms = {a.rel_path: a.name for a in albums}

    def lignee(rel):
        """Le nom du dossier et ceux de tous ses parents : une photo rangée dans « Gourette / Repas »
        doit se trouver en cherchant « Gourette »."""
        mots, chemin = [], rel
        while chemin:
            if chemin in noms:
                mots.append(noms[chemin])
            if "/" not in chemin:
                break
            chemin = chemin.rsplit("/", 1)[0]
        return norm(" ".join(mots))

    modifies = []
    for a in albums:
        if vises is not None and a.rel_path not in vises:
            continue
        n = totaux.get(a.rel_path, 0)
        change = a.media_count != n
        if change or a.cover_auto_id is None:
            a.cover_auto_id = _auto_cover_id(a.rel_path) if n else None
            change = True
        a.media_count = n
        texte = lignee(a.rel_path)
        if a.search_text != texte:
            a.search_text = texte
            change = True
        if change:
            modifies.append(a)
    if modifies:
        Album.objects.bulk_update(modifies, ["media_count", "cover_auto", "search_text"], batch_size=200)
    return len(modifies)


def load_media_gps():
    """Réapplique les positions de photos posées à la main (sauvegardées à côté des photos).
    Utile après un rescan complet ou une base reconstruite."""
    try:
        data = json.loads((root() / MEDIA_GPS_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return
    n = 0
    for rel, coords in (data or {}).items():
        try:
            lat, lon = float(coords[0]), float(coords[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        n += Media.objects.filter(rel_path=rel).update(lat=lat, lon=lon, gps_source=MANUAL_GPS)
    if n:
        log.info("%s position(s) de photo réappliquée(s)", n)


def export_media_gps():
    items = {m.rel_path: [m.lat, m.lon] for m in
             Media.objects.filter(gps_source=MANUAL_GPS).only("rel_path", "lat", "lon") if m.lat is not None}
    p = root() / MEDIA_GPS_FILE
    try:
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps(items, ensure_ascii=False, indent=1), "utf-8")
    except OSError as exc:
        log.warning("export des positions de photos impossible : %s", exc)


# --- Parcours -------------------------------------------------------------------------------------------
def walk(base, rel, excluded):
    stack = [rel]
    while stack:
        d = stack.pop()
        try:
            entries = sorted(os.scandir(base / d), key=lambda e: e.name)
        except OSError:
            continue
        files = []
        for e in entries:
            if e.name.startswith(".") or e.name in excluded:
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(f"{d}/{e.name}")
                elif e.is_file():
                    st = e.stat()
                    files.append((e.name, st.st_size, st.st_mtime))
            except OSError:
                continue
        yield d, files


class Progress:
    def __init__(self, job):
        self.job, self.last = job, 0

    def tick(self, force=False, **kw):
        for k, v in kw.items():
            setattr(self.job, k, v)
        if force or time.time() - self.last > 1:
            self.last = time.time()
            self.job.save()
            if Job.objects.filter(pk=self.job.pk, status=Job.CANCELLING).exists():
                raise Cancelled()


def count_files(base, roots, excluded, prog):
    """Passage de comptage rapide (noms seulement, sans lire chaque fichier) : donne le total pour le pourcentage."""
    n, stack = 0, [r for r in roots if (base / r).is_dir()]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(base / d) as it:
                for e in it:
                    if e.name.startswith(".") or e.name in excluded:
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(f"{d}/{e.name}")
                        elif e.is_file():
                            n += 1
                    except OSError:
                        continue
        except OSError:
            continue
        prog.tick(current=d)
    return n


def run_scan(job):
    base = root()
    if not (base / MARKER).exists():
        job.status, job.message, job.finished_at = Job.ERROR, f"{base} introuvable ou non monté (fichier {MARKER} absent).", timezone.now()
        job.save()
        return
    p = job.params or {}
    scope, path = p.get("scope", "all"), p.get("path", "")
    job.status, job.started_at, job.phase = Job.RUNNING, timezone.now(), "count"
    job.seen = job.done = job.total = 0
    job.stats = {"new": 0, "updated": 0, "removed": 0, "errors": 0, "recent": 0, "ignored": 0}
    job.save()
    prog = Progress(job)
    try:
        _scan(job, prog, base, scope, path, p.get("allow_mass_delete", False))
        job.status, job.phase = Job.DONE, ""
    except Cancelled:
        job.status, job.message = Job.CANCELLED, "interrompu — relancez l'analyse pour reprendre"
    except Exception as exc:  # noqa
        log.exception("scan")
        job.status, job.message = Job.ERROR, str(exc)
    job.finished_at, job.current = timezone.now(), ""
    job.save()


def _scan(job, prog, base, scope, path, allow_mass_delete):
    load_places_file()
    excluded = set(get_setting("exclude_dirs"))
    albums, stats = Albums(), job.stats
    roots = {"phones": [settings.PHONES_DIR], "all": [settings.ALBUMS_DIR, settings.PHONES_DIR]}.get(scope, [path])
    prefixes = tuple(r + "/" for r in roots)
    prog.tick(True, phase="count", current="")
    stats["expected"] = count_files(base, roots, excluded, prog)
    prog.tick(True, phase="discover", seen=0, current="", stats=stats)
    known = {r: (s, m) for r, s, m in Media.objects.filter(
        **({} if scope != "path" else {"rel_path__startswith": path + "/"})).values_list("rel_path", "size", "mtime")
        if scope == "path" or r.startswith(prefixes)}
    seen, dirs_seen, todo, unknown = set(), set(), [], {}
    now = time.time()
    for r in roots:
        if not (base / r).is_dir():
            continue
        for d, files in walk(base, r, excluded):
            parts = d.split("/")
            if parts[0] == settings.ALBUMS_DIR and len(parts) > 1:
                album = albums.ensure(d)
            elif parts[0] == settings.PHONES_DIR and len(parts) > 1:
                album = albums.ensure(f"{parts[0]}/{parts[1]}", "phone")
            else:
                album = None
            if album:
                dirs_seen.add(album.rel_path)
            prog.tick(current=d, seen=job.seen + len(files))
            for name, size, mtime in files:
                kind, ext = classify(name)
                if is_temp(name) or ext in IGNORED_EXT:
                    stats["ignored"] += 1
                    continue
                if not kind:
                    unknown[ext] = unknown.get(ext, 0) + 1
                    continue
                if not album:
                    Issue.objects.get_or_create(kind="orphan", path=f"{d}/{name}", defaults={"message": "fichier hors d'un dossier d'album"})
                    continue
                rel = f"{d}/{name}"
                seen.add(rel)
                k = known.get(rel)
                if k and k[0] == size and abs(k[1] - mtime) < 1:
                    continue
                if now - mtime < settings.RECENT_FILE_SECONDS:
                    stats["recent"] += 1
                    seen.add(rel)
                    continue
                todo.append({"abs": str(base / rel), "rel": rel, "name": name, "size": size, "mtime": mtime,
                             "kind": kind, "album": album})
    if unknown:
        Setting.objects.update_or_create(key="unknown_ext", defaults={"value": unknown})
    # --- indexation ---
    prog.tick(True, phase="index", total=len(todo), done=0)
    for i in range(0, len(todo), 100):
        batch = todo[i:i + 100]
        existing = {m.rel_path: m for m in Media.objects.filter(rel_path__in=[b["rel"] for b in batch])}
        for b in batch:
            b["existing"] = existing.get(b["rel"])
        prog.tick(current=batch[0]["album"].rel_path)
        n, u, er = index_batch(batch)
        stats["new"] += n; stats["updated"] += u; stats["errors"] += er
        prog.tick(done=min(i + 100, len(todo)), stats=stats)
    # --- nettoyage ---
    prog.tick(True, phase="cleanup", current="")
    gone = [r for r in known if r not in seen]
    if gone and len(gone) > 50 and len(gone) > 0.2 * len(known) and not allow_mass_delete:
        job.message = (f"{len(gone)} fichiers semblent avoir disparu : suppression non effectuée par sécurité "
                       f"(disque débranché ?). Relancez avec « autoriser les suppressions en masse » si c'est voulu.")
        gone = []
    for i in range(0, len(gone), 500):
        chunk = list(Media.objects.filter(rel_path__in=gone[i:i + 500]).values_list("id", flat=True))
        for mid in chunk:
            thumbs.delete_derived(mid)
        Media.objects.filter(id__in=chunk).delete()
    stats["removed"] = len(gone)
    scoped = [a for a in albums.by_path.values() if a.rel_path.startswith(prefixes if scope != "path" else (path,))]
    if dirs_seen or scope == "phones":  # ne rien supprimer si le parcours n'a rien vu
        for a in scoped:
            if a.rel_path not in dirs_seen and not (base / a.rel_path).is_dir():
                a.delete()
    load_media_gps()        # après l'indexation : les photos existent, leurs positions peuvent revenir
    prog.tick(True, current="comptes et couvertures")
    # seuls les dossiers touchés — et leurs ancêtres — sont recalculés : une analyse courante n'en voit aucun
    touches = {e["album"].rel_path for e in todo} | {r.rsplit("/", 1)[0] for r in gone if "/" in r}
    refresh_album_stats(paths=touches)
    export_places_file()
    export_media_gps()
    prog.tick(True, stats=stats)


def index_single(album, abspath):
    """Indexe un fichier tout juste déposé (envoi par le site). Renvoie le Media."""
    st = os.stat(abspath)
    rel = os.path.relpath(abspath, root()).replace(os.sep, "/")
    kind, _ = classify(os.path.basename(abspath))
    e = {"abs": abspath, "rel": rel, "name": os.path.basename(abspath), "size": st.st_size, "mtime": st.st_mtime,
         "kind": kind, "album": album, "existing": Media.objects.filter(rel_path=rel).first()}
    index_batch([e])
    return Media.objects.get(rel_path=rel)
