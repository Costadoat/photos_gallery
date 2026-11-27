import datetime as dt
import hashlib
import os
import re
from pathlib import Path
from urllib.parse import unquote

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, F, Max, Min, Q
from django.db.models.functions import ExtractMonth, ExtractYear, Floor
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_http_methods, require_POST

from . import geocode, scanner, thumbs
from .http import ApiError, api, body, media_json, serve_file, zip_response
from .models import Album, Media, Place, Share
from .util import MANUAL_GPS, build_search_text, norm, parse_query, share_media, visible_albums, visible_media

User = get_user_model()


# --- Filtres communs (mosaïque, recherche, carte) ---------------------------------------------------------
def _date(s):
    try:
        return dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def filter_media(user, g, base=None):
    qs = visible_media(user) if base is None else base
    pq = parse_query(g.get("q", ""))
    for w in pq["words"]:
        # le mot peut être dans la photo elle-même, ou dans le nom d'un de ses dossiers — « Gourette »
        # trouve ainsi les photos rangées dans « Gourette / Repas »
        qs = qs.filter(Q(search_text__contains=w) | Q(album__search_text__contains=w))
    d_from, d_to = _date(g.get("date_from")), _date(g.get("date_to"))
    if d_to:
        d_to += dt.timedelta(days=1)
    d_from, d_to = d_from or pq["from"], d_to or pq["to"]
    if d_from: qs = qs.filter(day__gte=d_from)
    if d_to: qs = qs.filter(day__lt=d_to)
    if pq["month"]: qs = qs.filter(day__month=pq["month"])
    if g.get("hide_wa") == "1":  # fichiers WhatsApp : IMG-20241031-WA0012.jpg, VID-20241031-WA0003.mp4
        qs = qs.exclude(name__iregex=r"-WA[0-9]+")
    kind = {"photo": "P", "video": "V"}.get(g.get("type"))
    if kind: qs = qs.filter(kind=kind)
    scope = g.get("scope", "")
    if scope == "albums": qs = qs.filter(album__kind="album")
    elif scope == "phones": qs = qs.filter(album__kind="phone")
    elif scope.startswith("phone:") and scope[6:].isdigit(): qs = qs.filter(album__kind="phone", album__owner_id=int(scope[6:]))
    if g.get("album", "").isdigit():
        a = Album.objects.filter(pk=int(g["album"])).first()
        if not a: raise Http404
        qs = qs.filter(rel_path__startswith=a.rel_path + "/") if g.get("recursive") == "1" else qs.filter(album=a)
    if g.get("share", "").isdigit():  # contenu d'un de ses liens de partage (page Partages)
        sh = Share.objects.filter(pk=int(g["share"])).first()
        if not sh or (sh.created_by_id != user.id and not user.is_superuser): raise Http404
        qs = qs.filter(pk__in=share_media(sh).values("id"))
    bbox = g.get("bbox")
    if bbox:
        try:
            w, s, e, n = (float(x) for x in bbox.split(","))
        except ValueError:
            raise ApiError("bbox invalide")
        qs = qs.filter(lat__gte=s, lat__lte=n, lon__gte=w, lon__lte=e)
    if g.get("has_gps") == "1": qs = qs.filter(lat__isnull=False)
    return qs


@api()
def media_list(request):
    qs = filter_media(request.user, request.GET).order_by("-taken_at", "-id")
    off = max(int(request.GET.get("offset", 0) or 0), 0)
    lim = min(int(request.GET.get("limit", 120) or 120), 300)
    rows = list(qs[off:off + lim + 1])
    out = {"items": [media_json(m) for m in rows[:lim]], "has_more": len(rows) > lim}
    if off == 0:
        out["count"] = qs.count()
    return JsonResponse(out)


@api()
def media_detail(request, mid):
    m = get_visible(request.user, mid)
    if request.method == "PATCH":
        b = body(request)
        champs = []
        if "description" in b:
            m.description = str(b.get("description", ""))[:5000]
            m.search_text = build_search_text(m)
            champs += ["description", "search_text"]
        if "lat" in b and request.user.is_superuser:
            _set_media_position(m, b)
            champs += ["lat", "lon", "gps_source"]
        if champs:
            m.save(update_fields=champs)
            if "lat" in champs:
                scanner.export_media_gps()   # sauvegardé tout de suite, à côté des photos
    a, crumbs = m.album, []
    while a:
        crumbs.insert(0, {"id": a.id, "name": a.name}); a = a.parent
    d = media_json(m)
    d.update(exif=m.exif, description=m.description, size=m.size, gps_source=m.gps_source, codec=m.codec,
             album={"id": m.album_id, "name": m.album.name, "kind": m.album.kind, "crumbs": crumbs},
             place=m.album.place.display_name if m.album.place_id and m.album.place.status == "ok" else "",
             owner=m.album.owner.first_name if m.album.owner_id else "",
             can_place=request.user.is_superuser)
    return JsonResponse(d)


def _set_media_position(m, b):
    """Place une photo à la main, ou la rend à la règle automatique quand la position est vidée.
    La source « manual » est celle que ni le géocodage d'un dossier ni une réindexation ne touchent."""
    if b.get("lat") is None:
        lieu = m.album.place
        if lieu and lieu.status == Place.OK and not m.album.no_place:
            m.lat, m.lon, m.gps_source = lieu.lat, lieu.lon, "folder"
        else:
            m.lat = m.lon = None
            m.gps_source = ""
        return
    try:
        lat, lon = float(b["lat"]), float(b["lon"])
    except (TypeError, ValueError, KeyError):
        raise ApiError("Coordonnées invalides")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ApiError("Coordonnées invalides")
    m.lat, m.lon, m.gps_source = lat, lon, MANUAL_GPS


def get_visible(user, mid):
    m = visible_media(user).filter(pk=mid).select_related("album", "album__place", "album__owner").first()
    if not m: raise Http404
    return m


@api()
def timeline(request):
    qs = filter_media(request.user, request.GET).filter(day__isnull=False)
    rows = qs.annotate(y=ExtractYear("day"), m=ExtractMonth("day")).values("y", "m").annotate(n=Count("id")).order_by("-y", "-m")
    return JsonResponse({"months": list(rows)})


@api()
def map_clusters(request):
    """Regroupement par cases géographiques : à petit zoom des bulles, à fort zoom les photos une à une."""
    g = request.GET
    try:
        zoom = max(0, min(int(g.get("zoom", 3)), 22))
    except ValueError:
        raise ApiError("zoom invalide")
    qs = filter_media(request.user, g).filter(lat__isnull=False)
    out = {}
    if g.get("init") == "1":
        b = qs.aggregate(s=Min("lat"), n=Max("lat"), w=Min("lon"), e=Max("lon"), c=Count("id"))
        out["bounds"], out["total"] = ([[b["s"], b["w"]], [b["n"], b["e"]]] if b["c"] else None), b["c"]
    if g.get("bbox"):
        cell = 70.0 / (2 ** zoom)
        rows = (qs.annotate(cy=Floor(F("lat") / cell), cx=Floor(F("lon") / cell)).values("cy", "cx")
                .annotate(n=Count("id"), la=Avg("lat"), lo=Avg("lon"), sid=Max("id")).order_by("-n")[:600])
        out["clusters"] = [{"lat": r["la"], "lon": r["lo"], "n": r["n"], "id": r["sid"]} for r in rows]
    return JsonResponse(out)


# --- Albums ----------------------------------------------------------------------------------------------------
def auto_cover(vm):
    """Couverture automatique : la photo du milieu de l'album (dans l'ordre chronologique), les vidéos seulement s'il
    n'y a aucune photo. La première photo d'un dossier est souvent un essai ou une photo ratée."""
    for qs in (vm.filter(kind="P"), vm):
        n = qs.count()
        if n:
            return qs.order_by("taken_at", "id").values_list("id", flat=True)[n // 2:n // 2 + 1].first()
    return None


def hidden_paths(user):
    """Chemins des dossiers restreints que cet utilisateur ne peut pas voir. Vide pour un administrateur,
    et vide tant qu'aucun dossier n'est restreint : une seule requête, une fois par page."""
    if user.is_superuser:
        return ()
    return tuple(Album.objects.filter(restricted=True).exclude(allowed_users=user).exclude(owner=user)
                 .values_list("rel_path", flat=True))


def album_json(a, user, with_cover=True, hidden=None):
    """Le compteur et la couverture viennent de la base, où l'analyse les a rangés — les recalculer ici
    coûtait 176 ms par vignette. On ne recalcule à la volée que si le sous-arbre contient un dossier
    que cet utilisateur n'a pas le droit de voir, auquel cas le compte en base serait trop généreux."""
    if hidden is None:
        hidden = hidden_paths(user)
    cache_ok = not any(h == a.rel_path or h.startswith(a.rel_path + "/") for h in hidden)
    vm = None
    if cache_ok:
        count, auto = a.media_count, a.cover_auto_id
    else:
        vm = visible_media(user).filter(rel_path__startswith=a.rel_path + "/")
        count, auto = vm.count(), auto_cover(vm)
    manual = False
    if a.cover_id:   # rare : on vérifie que la couverture choisie est toujours là et visible
        if vm is None:
            vm = visible_media(user).filter(rel_path__startswith=a.rel_path + "/")
        manual = vm.filter(pk=a.cover_id).exists()
    d = {"id": a.id, "name": a.name, "kind": a.kind, "date": a.date.isoformat() if a.date else None,
         "date_end": a.date_end.isoformat() if a.date_end else None,
         "description": a.description, "restricted": a.restricted, "place_query": a.place_query,
         "place": a.place.display_name if a.place_id and a.place.status == "ok" else "",
         "place_status": a.place.status if a.place_id else "", "no_place": a.no_place, "count": count,
         "cover_manual": manual}
    if with_cover:
        d["cover"] = a.cover_id if manual else auto
    return d


@api()
def album_search(request):
    """Les dossiers dont le nom contient tous les mots cherchés.

    Le tri des noms se fait en mémoire : ils sont deux mille et il faut ignorer accents et casse, ce qu'un
    `LIKE` ne sait pas faire. On ne regarde que le nom propre du dossier, pas celui de ses parents, sans quoi
    chercher « Gourette » remonterait aussi tous ses sous-dossiers."""
    mots = parse_query(request.GET.get("q", ""))["words"]
    if not mots:
        return JsonResponse({"albums": []})
    trouves = [a for a in visible_albums(request.user).filter(kind="album").select_related("place")
               if all(w in norm(a.name) for w in mots)]
    trouves.sort(key=lambda a: (a.date is None, a.date and -a.date.toordinal(), a.name))
    caches = hidden_paths(request.user)
    return JsonResponse({"albums": [album_json(a, request.user, hidden=caches) for a in trouves[:60]],
                         "total": len(trouves)})


@api()
def album_view(request, aid):
    user = request.user
    if aid == "root":
        kids = visible_albums(user).filter(parent=None, kind="album").select_related("place")
        a, crumbs = None, []
    else:
        a = visible_albums(user).filter(pk=aid).select_related("place", "parent").first()
        if not a: raise Http404
        kids = visible_albums(user).filter(parent=a).select_related("place")
        crumbs, p = [], a
        while p:
            crumbs.insert(0, {"id": p.id, "name": p.name}); p = p.parent
    kids = kids.order_by("-date", "name")
    caches = hidden_paths(user)
    out = {"album": None, "children": [album_json(k, user, hidden=caches) for k in kids], "crumbs": crumbs}
    if a:
        out["album"] = album_json(a, user, with_cover=False, hidden=caches)
        out["album"]["allowed_users"] = list(a.allowed_users.values_list("id", flat=True)) if user.is_superuser else []
        out["album"]["direct_count"] = a.media.count()
    return JsonResponse(out)


_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def safe_name(s, maxlen=200):
    return _BAD.sub(" ", s).strip(" .")[:maxlen].strip(" .")


@require_POST
@api()
def album_create(request):
    b = body(request)
    date = b.get("date")
    try:
        dt.date.fromisoformat(date)
    except (TypeError, ValueError):
        raise ApiError("Date invalide")
    place = b.get("place") or {}
    label = safe_name(str(place.get("label") or b.get("label") or ""))
    name = safe_name(f"{date} {label}")
    parent_rel = settings.ALBUMS_DIR
    if b.get("parent_id"):
        parent = visible_albums(request.user).filter(pk=b["parent_id"], kind="album").first()
        if not parent: raise Http404
        parent_rel = parent.rel_path
    rel = f"{parent_rel}/{name}"
    path = Path(settings.PHOTOS_ROOT) / rel
    path.mkdir(parents=True, exist_ok=True)
    try: os.chmod(path, 0o2775)
    except OSError: pass
    album = scanner.Albums().ensure(rel)
    # Le lieu ne figure que dans le nom du dossier, sauf pour l'administrateur qui peut le poser lui-même.
    # Sans ce contrôle, un compte pourrait écraser un lieu déjà confirmé (la clé est le nom du lieu,
    # partagée par tous les dossiers qui le portent).
    if label and place.get("lat") is not None and request.user.is_superuser:
        p, _ = Place.objects.update_or_create(key=norm(label), defaults={
            "label": label, "display_name": str(place.get("display_name", ""))[:500], "lat": float(place["lat"]),
            "lon": float(place["lon"]), "status": Place.OK, "manual": True})
        album.place = p
        album.save()
        geocode.apply_place(p)
        scanner.export_places_file()
    return JsonResponse({"id": album.id, "name": album.name})


@require_http_methods(["PATCH", "POST"])
@api()
def album_update(request, aid):
    a = visible_albums(request.user).filter(pk=aid).first()
    if not a: raise Http404
    b = body(request)
    if "description" in b:
        a.description = str(b["description"])[:5000]
    place_changed, old_place = False, a.place_id
    if request.user.is_superuser:
        chosen = b.get("place") or None
        if chosen and chosen.get("lat") is not None:
            # l'utilisateur a choisi un candidat dans la liste : on l'enregistre tel quel, sans repasser
            # par le worker. Le lieu est partagé par tous les dossiers de même texte.
            label = str(chosen.get("label") or "").strip()[:255]
            if not label:
                raise ApiError("Lieu sans nom")
            try:
                lat, lon = float(chosen["lat"]), float(chosen["lon"])
            except (TypeError, ValueError, KeyError):
                raise ApiError("Coordonnées invalides")
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ApiError("Coordonnées invalides")
            Place.objects.update_or_create(key=norm(label), defaults={
                "label": label, "display_name": str(chosen.get("display_name") or label)[:500],
                "lat": lat, "lon": lon, "status": Place.OK, "manual": True, "candidates": []})
            a.place_query, a.place_manual, a.no_place = label, True, False
            place_changed = True
        elif "place_query" in b and str(b["place_query"]).strip() != a.place_query:
            q = str(b["place_query"]).strip()[:255]
            if q:
                a.place_query, a.place_manual = q, True
            else:  # champ vidé : retour à la règle automatique
                a.place_manual = False
                scanner.Albums.derive(a)
            place_changed = True
        if "no_place" in b and bool(b["no_place"]) != a.no_place:
            a.no_place = bool(b["no_place"])  # ne concerne QUE ce dossier, jamais ses sous-dossiers
            place_changed = True
        if "restricted" in b:
            ids = [int(i) for i in b.get("allowed_users", [])]
            targets = [a]
            if b.get("apply_children"):
                targets += list(Album.objects.filter(rel_path__startswith=a.rel_path + "/"))
            for t in targets:
                t.restricted = bool(b["restricted"])
                t.save()
                t.allowed_users.set(ids if t.restricted else [])
    a.save()
    if place_changed:
        _relocate([a])
        scanner.export_places_file()
        if old_place and a.place_id != old_place:
            # les sous-dossiers qui héritaient de l'ancien lieu de ce dossier le recalculent (ex. dossier « costa »
            # passé en « non localisé » : ses sous-dossiers retrouvent le lieu de leur propre nom).
            _relocate(list(Album.objects.filter(rel_path__startswith=a.rel_path + "/", place_id=old_place).order_by("rel_path")))
    return JsonResponse({"ok": True})


def _relocate(albums):
    """Recalcule le lieu de dossiers (parents d'abord) puis la position que leurs photos sans GPS propre en tirent."""
    ok_places, clear = set(), []
    for t in albums:
        scanner.Albums.ensure_place(t, t.parent)
        t.save()
        if t.place_id and t.place.status == Place.OK:
            ok_places.add(t.place_id)
        else:
            clear.append(t.id)
    if clear:
        Media.objects.filter(album_id__in=clear, gps_source="folder").update(lat=None, lon=None, gps_source="")
    for place in Place.objects.filter(id__in=ok_places):
        geocode.apply_place(place)


@require_POST
@api()
def album_cover(request, aid):
    """Choisit la couverture d'un dossier (media_id) ou revient au choix automatique (media_id vide)."""
    a = visible_albums(request.user).filter(pk=aid).first()
    if not a: raise Http404
    mid = body(request).get("media_id")
    if mid is None:
        a.cover = None
    else:
        m = visible_media(request.user).filter(pk=mid, rel_path__startswith=a.rel_path + "/").first()
        if not m:
            raise ApiError("Cette photo n'appartient pas à ce dossier.")
        a.cover = m
    a.save(update_fields=["cover"])
    return JsonResponse({"ok": True})


@require_POST
@api(admin=True)
def album_scan(request, aid):
    from .models import Job
    a = Album.objects.filter(pk=aid).first()
    if not a: raise Http404
    Job.objects.create(params={"scope": "path", "path": a.rel_path})
    return JsonResponse({"ok": True})


@api()
def album_zip(request, aid):
    a = visible_albums(request.user).filter(pk=aid).first()
    if not a: raise Http404
    cut = len(os.path.dirname(a.rel_path)) + 1
    items = visible_media(request.user).filter(rel_path__startswith=a.rel_path + "/").order_by("rel_path").values_list("rel_path", flat=True)
    return zip_response(((r[cut:], Path(settings.PHOTOS_ROOT) / r) for r in items.iterator()), f"{a.name}.zip")


# --- Envoi de fichiers (par morceaux, reprenable) -------------------------------------------------------------
def _part(album, name, total):
    h = hashlib.sha1(f"{album.id}|{name}|{total}".encode()).hexdigest()
    d = Path(settings.PHOTOS_ROOT) / ".uploads"
    d.mkdir(exist_ok=True)
    return d / f"{h}.part"


@api()
def upload(request, aid):
    album = visible_albums(request.user).filter(pk=aid, kind="album").first()
    if not album: raise Http404
    name = safe_name(os.path.basename(unquote(request.headers.get("X-File-Name", request.GET.get("name", "")))))
    try:
        total = int(request.headers.get("X-Total-Size", request.GET.get("size", "")))
    except ValueError:
        raise ApiError("taille manquante")
    kind, ext = scanner.classify(name)
    if not name or not kind:
        raise ApiError(f"Format non pris en charge ({ext or 'sans extension'}). Les fichiers RAW (.RAF) sont ignorés.", 415)
    part = _part(album, name, total)
    cur = part.stat().st_size if part.exists() else 0
    if request.method == "GET":
        return JsonResponse({"offset": cur})
    offset = int(request.headers.get("X-Offset", 0))
    if offset != cur:
        return JsonResponse({"error": "offset", "offset": cur}, status=409)
    with open(part, "ab") as f:
        while True:
            chunk = request.read(1 << 20)
            if not chunk: break
            f.write(chunk)
    if part.stat().st_size < total:
        return JsonResponse({"offset": part.stat().st_size})
    dest = Path(settings.PHOTOS_ROOT) / album.rel_path / name
    fp = scanner.fingerprint(str(part), total)
    if Media.objects.filter(album=album, fingerprint=fp).exists() or (dest.exists() and dest.stat().st_size == total):
        part.unlink()
        return JsonResponse({"done": True, "duplicate": True})
    n = 1
    while dest.exists():
        dest = dest.with_name(f"{Path(name).stem} ({n}){ext}"); n += 1
    os.replace(part, dest)
    try: os.chmod(dest, 0o664)
    except OSError: pass
    m = scanner.index_single(album, str(dest))
    return JsonResponse({"done": True, "id": m.id})


# --- Fichiers protégés -----------------------------------------------------------------------------------------
def variant_response(request, m, variant, guest=False, name_for_download=True):
    """Sert une version d'un média. Pour un invité : jamais de GPS (aperçus ré-encodés, copies nettoyées)."""
    base = Path(settings.PHOTOS_ROOT)
    if variant == "thumb":
        p = thumbs.thumb_path(m.id)
        if not p.exists():
            status, err = thumbs.make_thumb(m.id, str(base / m.rel_path), m.kind, m.duration)
            Media.objects.filter(pk=m.pk).update(thumb_status=status)
            if status != 1: raise Http404
        return serve_file(request, p, max_age=86400 * 30)
    if variant == "preview":
        if m.kind == "V":
            return variant_response(request, m, "thumb", guest)
        ext = os.path.splitext(m.name)[1].lower()
        small = 0 < max(m.width or 0, m.height or 0) <= settings.PREVIEW_SIZE
        if ext == ".gif" or (ext in (".jpg", ".jpeg", ".png", ".webp") and small):
            # Déjà assez petite (ou animée) : inutile de la ré-encoder, on sert l'original (sans GPS pour un invité).
            return serve_file(request, thumbs.stripped_copy(m) if guest else base / m.rel_path, max_age=86400 * 30)
        try:
            return serve_file(request, thumbs.make_preview(m.id, str(base / m.rel_path)), max_age=86400 * 30)
        except Exception:  # noqa
            raise Http404
    if variant == "video" and m.kind == "V":
        w = thumbs.web_path(m.id)
        if m.web_status == 2 and w.exists():
            return serve_file(request, w, name=m.name)
        return serve_file(request, thumbs.stripped_copy(m) if guest else base / m.rel_path, name=m.name)
    if variant in ("original", "download"):
        src = thumbs.stripped_copy(m) if guest else base / m.rel_path
        return serve_file(request, src, name=m.name, download=variant == "download")
    raise Http404


@api()
def file_view(request, variant, mid):
    return variant_response(request, get_visible(request.user, mid), variant)
