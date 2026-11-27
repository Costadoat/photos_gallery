import datetime as dt
import logging
import time
from collections import Counter, defaultdict
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import geocode, scanner
from .http import ApiError, api, body, user_json
from .models import Album, Issue, Job, Media, Place, Setting
from .util import DEFAULT_SETTINGS, get_setting

User = get_user_model()
log = logging.getLogger("gallery")


def percent(j):
    """Une seule barre pour toute l'analyse : recherche 0-10 %, lecture des fichiers 10-97 %, nettoyage 97-100 %."""
    if j.status == Job.DONE:
        return 100.0
    if j.phase == "discover":
        exp = (j.stats or {}).get("expected") or 0
        return round(10 * min(1, j.seen / exp), 1) if exp else 0.0
    if j.phase == "index":
        return round(10 + 87 * min(1, j.done / j.total), 1) if j.total else 97.0
    return 97.0 if j.phase == "cleanup" else 0.0


def job_json(j):
    return None if not j else {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in {
        "id": j.id, "status": j.status, "phase": j.phase, "seen": j.seen, "total": j.total, "done": j.done,
        "current": j.current, "stats": j.stats, "message": j.message, "scope": (j.params or {}).get("scope"),
        "auto": (j.params or {}).get("auto", False), "percent": percent(j), "expected": (j.stats or {}).get("expected", 0), "started_at": j.started_at, "finished_at": j.finished_at}.items()}


@api()
def status(request):
    job = Job.objects.filter(status__in=[Job.RUNNING, Job.CANCELLING, Job.QUEUED]).order_by("id").first() \
        or Job.objects.order_by("-id").first()
    counts = {"media": Media.objects.count(), "videos": Media.objects.filter(kind="V").count(),
              "thumbs_pending": Media.objects.filter(thumb_status=0).count(),
              "web_pending": Media.objects.filter(web_status=1).count(),
              "places_review": Place.objects.filter(status__in=[Place.AMBIGUOUS, Place.NOTFOUND], albums__isnull=False).distinct().count(),
              "places_pending": Place.objects.filter(status=Place.PENDING, albums__isnull=False).distinct().count(),
              "issues": Issue.objects.count(), "albums": Album.objects.count()}
    hb = getattr(Setting.objects.filter(key="worker_heartbeat").first(), "value", 0)
    fresh = timezone.now() - dt.timedelta(minutes=5)
    alive = time.time() - float(hb or 0) < 300 or Job.objects.filter(status=Job.RUNNING, updated_at__gt=fresh).exists()
    return JsonResponse({"worker_alive": alive, "job": job_json(job), "counts": counts, "unknown_ext": getattr(Setting.objects.filter(key="unknown_ext").first(), "value", {})})


@require_POST
@api(admin=True)
def scan(request):
    b = body(request)
    scope = b.get("scope", "all")
    if scope not in ("all", "phones"):
        raise ApiError("scope invalide")
    if Job.objects.filter(status__in=[Job.QUEUED, Job.RUNNING]).exists():
        raise ApiError("Une analyse est déjà en cours ou en attente.", 409)
    Job.objects.create(params={"scope": scope, "allow_mass_delete": bool(b.get("allow_mass_delete"))})
    return JsonResponse({"ok": True})


@require_POST
@api(admin=True)
def job_cancel(request, jid):
    Job.objects.filter(pk=jid, status=Job.QUEUED).update(status=Job.CANCELLED, message="annulée avant de démarrer", finished_at=timezone.now())
    Job.objects.filter(pk=jid, status=Job.RUNNING).update(status=Job.CANCELLING)  # le worker s'arrête à la prochaine seconde
    return JsonResponse({"ok": True})


@api(admin=True)
def issues(request):
    if request.method == "DELETE":
        Issue.objects.filter(**({"kind": request.GET["kind"]} if request.GET.get("kind") else {})).delete()
        return JsonResponse({"ok": True})
    qs = Issue.objects.order_by("-id")
    if request.GET.get("kind"): qs = qs.filter(kind=request.GET["kind"])
    kinds = {}
    for k in Issue.objects.values_list("kind", flat=True):
        kinds[k] = kinds.get(k, 0) + 1
    return JsonResponse({"kinds": kinds, "items": [{"id": i.id, "kind": i.kind, "path": i.path, "message": i.message,
                                                    "at": i.created_at.isoformat()} for i in qs[:200]]})


# --- Lieux à confirmer -------------------------------------------------------------------------------------------
# Choisir les lieux est réservé à l'administrateur : l'écran de confirmation, la décision et la recherche
# sur la carte. Les autres comptes nomment leurs dossiers, le lieu est cherché en tâche de fond.
@api(admin=True)
def places_review(request):
    """Les lieux qui attendent une décision, avec les propositions venues du voisinage : le lieu du dossier
    parent et ceux des sous-dossiers déjà localisés. C'est souvent la bonne réponse, et elle est à un clic.

    Tout est assemblé en une poignée de requêtes : l'écran se rafraîchit toutes les quinze secondes et
    la liste compte plusieurs centaines d'entrées."""
    places = list(Place.objects.filter(status__in=[Place.AMBIGUOUS, Place.NOTFOUND, Place.PENDING],
                                       albums__isnull=False).distinct().order_by("label"))
    ids = [p.id for p in places]
    albums = list(Album.objects.filter(place_id__in=ids)
                  .values("id", "place_id", "name", "parent_id", "rel_path").order_by("rel_path"))

    par_lieu = defaultdict(list)
    for a in albums:
        par_lieu[a["place_id"]].append(a)
    medias = {r["album__place_id"]: r["n"] for r in
              Media.objects.filter(album__place_id__in=ids).values("album__place_id").annotate(n=Count("id"))}

    # lieu du dossier parent, puis lieux des sous-dossiers, en deux requêtes
    lieu_du_parent = dict(Album.objects.filter(id__in={a["parent_id"] for a in albums if a["parent_id"]})
                          .exclude(place=None).values_list("id", "place_id"))
    enfants = defaultdict(list)
    for parent_id, lieu_id in (Album.objects.filter(parent_id__in=[a["id"] for a in albums])
                               .exclude(place=None).values_list("parent_id", "place_id")):
        enfants[parent_id].append(lieu_id)
    voulus = set(lieu_du_parent.values()) | {l for v in enfants.values() for l in v}
    places_ok = {q.id: q for q in Place.objects.filter(id__in=voulus, status=Place.OK, lat__isnull=False)}

    out = []
    for p in places:
        mes_albums = par_lieu.get(p.id, [])
        compte, origine = Counter(), {}
        for a in mes_albums:
            parent = places_ok.get(lieu_du_parent.get(a["parent_id"]))
            if parent and parent.id != p.id:
                compte[parent.id] += 1
                origine[parent.id] = "dossier parent"
            for lieu_id in enfants.get(a["id"], []):
                enfant = places_ok.get(lieu_id)
                if enfant and enfant.id != p.id:
                    compte[enfant.id] += 1
                    origine.setdefault(enfant.id, "sous-dossier")
        suggestions = [{"label": places_ok[i].label, "display_name": places_ok[i].display_name,
                        "lat": places_ok[i].lat, "lon": places_ok[i].lon,
                        "source": origine[i], "count": n} for i, n in compte.most_common(5)]
        out.append({"id": p.id, "label": p.label, "status": p.status, "candidates": p.candidates,
                    "albums": [{"id": a["id"], "name": a["name"], "path": a["rel_path"]}
                               for a in mes_albums[:8]],
                    "albums_total": len(mes_albums), "media": medias.get(p.id, 0),
                    "suggestions": suggestions})
    return JsonResponse({"places": out})


@require_POST
@api(admin=True)
def place_resolve(request, pid):
    p = Place.objects.filter(pk=pid).first()
    if not p: raise Http404
    b = body(request)
    if b.get("no_place"):
        # « Ne pas localiser » : vaut pour tous les dossiers qui cherchaient ce même texte, ce qui règle
        # d'un clic les « Anniversaire », « Réveillon » et autres noms qui ne désignent aucun lieu.
        albums = list(Album.objects.filter(place=p))
        ids = [a.id for a in albums]
        Album.objects.filter(id__in=ids).update(no_place=True, place=None)
        Media.objects.filter(album_id__in=ids, gps_source="folder").update(lat=None, lon=None, gps_source="")
        for a in albums:
            a.no_place, a.place = True, None
        geocode.refresh_search_text(albums)
        if not p.manual:
            p.delete()          # plus aucun dossier ne s'y rattache
        return JsonResponse({"ok": True, "no_place": True, "albums": len(ids)})
    if b.get("label"):  # l'utilisateur reformule (« Lisbonne, Portugal ») : nouveau géocodage par le worker
        p.label, p.status = str(b["label"]).strip()[:255], Place.PENDING
        p.save()
        return JsonResponse({"ok": True, "pending": True})
    if "candidate" in b:
        c = p.candidates[int(b["candidate"])]
        lat, lon, name = c["lat"], c["lon"], c["display_name"]
    else:
        lat, lon, name = float(b["lat"]), float(b["lon"]), str(b.get("display_name") or p.label)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ApiError("Coordonnées invalides")
    p.lat, p.lon, p.display_name, p.status, p.manual = lat, lon, name[:500], Place.OK, True
    p.save()
    geocode.apply_place(p)
    scanner.export_places_file()
    return JsonResponse({"ok": True})


@api(admin=True)
def geocode_search(request):
    q = request.GET.get("q", "").strip()
    if not q: return JsonResponse({"results": []})
    try:
        # interactive : passe devant le travail de fond du worker (voir geocode._throttle)
        return JsonResponse({"results": geocode.search(q, 5, interactive=True)})
    except geocode.GeocodeError as e:
        log.warning("géocodage : %s", e)
        raise ApiError(str(e), 502)
    except Exception:  # noqa
        log.exception("géocodage")
        raise ApiError("Erreur inattendue du géocodage (détails : journalctl -u gallery-web).", 502)


# --- Comptes -----------------------------------------------------------------------------------------------------
@api(admin=True)
def users(request):
    if request.method == "POST":
        b = body(request)
        username = str(b.get("username", "")).strip().lower()
        if not username.isalnum() or User.objects.filter(username=username).exists():
            raise ApiError("Identifiant invalide ou déjà pris (lettres et chiffres seulement).")
        try:
            password_validation.validate_password(b.get("password", ""))
        except ValidationError as e:
            raise ApiError(" ".join(e.messages))
        u = User.objects.create_user(username, email=b.get("email", ""), password=b["password"], first_name=b.get("first_name", ""),
                                     is_superuser=bool(b.get("is_admin")), is_staff=bool(b.get("is_admin")))
        d = Path(settings.PHOTOS_ROOT) / settings.PHONES_DIR / username
        d.mkdir(parents=True, exist_ok=True)
        return JsonResponse(user_json(u))
    return JsonResponse({"users": [user_json(u) for u in User.objects.order_by("id")]})


@api(admin=True)
def user_update(request, uid):
    u = User.objects.filter(pk=uid).first()
    if not u: raise Http404
    b = body(request)
    if u.id == request.user.id and (b.get("is_active") is False or b.get("is_admin") is False):
        raise ApiError("Vous ne pouvez pas retirer vos propres droits.")
    for k in ("first_name", "email"):
        if k in b: setattr(u, k, str(b[k]).strip()[:150])
    if "is_active" in b: u.is_active = bool(b["is_active"])
    if "is_admin" in b: u.is_superuser = u.is_staff = bool(b["is_admin"])
    if b.get("password"):
        try:
            password_validation.validate_password(b["password"], u)
        except ValidationError as e:
            raise ApiError(" ".join(e.messages))
        u.set_password(b["password"])
    u.save()
    return JsonResponse(user_json(u))


@api(admin=True)
def app_settings(request):
    if request.method == "PUT":
        b = body(request)
        for k, default in DEFAULT_SETTINGS.items():
            if k in b:
                v = [str(x).strip() for x in b[k] if str(x).strip()] if isinstance(default, list) else max(int(b[k]), 0)
                Setting.objects.update_or_create(key=k, defaults={"value": v})
    return JsonResponse({k: get_setting(k) for k in DEFAULT_SETTINGS})
