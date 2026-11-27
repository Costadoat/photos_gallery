import datetime as dt
from pathlib import Path

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST

from .http import ApiError, api, body, media_json, throttled, zip_response
from .models import Album, Media, Share
from .util import TZ, share_media, visible_albums, visible_media
from .views_media import variant_response


def share_json(s, full=True):
    now = timezone.now()
    d = {"id": s.id, "name": s.name, "token": s.token, "url": f"{settings.SITE_URL}/s/{s.token}",
         "created_at": s.created_at.isoformat(), "expires_at": s.expires_at.isoformat(), "expired": s.expires_at <= now,
         "revoked": s.revoked, "allow_download": s.allow_download, "has_password": bool(s.password_hash),
         "visits": s.visits, "owner": s.created_by.first_name or s.created_by.username}
    if full:
        d["count"] = share_media(s).count()
        d["albums"] = list(s.albums.values_list("name", flat=True))
    return d


def _expiry(b, default_days=7):
    if b.get("expires_date"):
        try:
            d = dt.date.fromisoformat(b["expires_date"])
        except ValueError:
            raise ApiError("Date invalide")
        return dt.datetime.combine(d, dt.time(23, 59, 59), tzinfo=TZ)
    days = float(b.get("days") or default_days)
    if not 0 < days <= 3650:
        raise ApiError("Durée invalide")
    return timezone.now() + dt.timedelta(days=days)


def _own(request, sid):
    s = Share.objects.select_related("created_by").filter(pk=sid).first()
    if not s or (s.created_by_id != request.user.id and not request.user.is_superuser):
        raise Http404
    return s


@api()
def shares(request):
    if request.method == "POST":
        b = body(request)
        media = visible_media(request.user).filter(pk__in=b.get("media_ids", []))
        albums = visible_albums(request.user).filter(pk__in=b.get("album_ids", []))
        if not media.exists() and not albums.exists():
            raise ApiError("Rien à partager : choisissez des photos ou un dossier.")
        s = Share.objects.create(created_by=request.user, name=(b.get("name") or "Partage").strip()[:120],
                                 expires_at=_expiry(b), allow_download=bool(b.get("allow_download", True)),
                                 password_hash=make_password(b["password"]) if b.get("password") else "")
        s.media.set(media)
        s.albums.set(albums)
        return JsonResponse(share_json(s))
    qs = Share.objects.select_related("created_by").order_by("-created_at")
    if not request.user.is_superuser:
        qs = qs.filter(created_by=request.user)
    return JsonResponse({"shares": [share_json(s) for s in qs[:200]]})


@api()
def share_detail(request, sid):
    s = _own(request, sid)
    if request.method == "DELETE":
        s.delete()
        return JsonResponse({"ok": True})
    b = body(request)
    if "extend_days" in b:  # prolonger à partir de l'échéance, ou de maintenant si le lien est déjà expiré
        s.expires_at = max(s.expires_at, timezone.now()) + dt.timedelta(days=float(b["extend_days"]))
    if "expires_date" in b or "days" in b:
        s.expires_at = _expiry(b)
    for k in ("revoked", "allow_download"):
        if k in b: setattr(s, k, bool(b[k]))
    if "name" in b: s.name = str(b["name"]).strip()[:120] or s.name
    if "password" in b: s.password_hash = make_password(b["password"]) if b["password"] else ""
    s.save()
    return JsonResponse(share_json(s))


@api()
def share_media_edit(request, sid):
    """Ajouter (POST) ou retirer (DELETE) des photos d'un partage existant."""
    s = _own(request, sid)
    ids = body(request).get("media_ids", [])
    if request.method == "DELETE":
        s.media.remove(*Media.objects.filter(pk__in=ids))
    else:
        s.media.add(*visible_media(request.user).filter(pk__in=ids))
    return JsonResponse(share_json(s))


# --- Côté invité (sans compte) ---------------------------------------------------------------------------------
def _share(request, token, need_unlock=True):
    s = Share.objects.filter(token=token).first()
    if not s:  # jeton inconnu : on freine ceux qui essaient au hasard
        if throttled(request, "sharebad", 30, 600):
            raise ApiError("Trop de tentatives.", 429)
        raise Http404
    if s.revoked or s.expires_at <= timezone.now():
        raise ApiError("expired", 410)  # vérifié à chaque requête, y compris pour les images
    if need_unlock and s.password_hash and token not in request.session.get("share_ok", []):
        raise ApiError("locked", 403)
    return s


@ensure_csrf_cookie
@api(login=False)
def share_public(request, token):
    s = _share(request, token, need_unlock=False)
    locked = bool(s.password_hash) and token not in request.session.get("share_ok", [])
    seen = request.session.get("share_seen", [])
    if token not in seen and not locked:
        Share.objects.filter(pk=s.pk).update(visits=s.visits + 1)
        request.session["share_seen"] = seen[-50:] + [token]
    return JsonResponse({"name": s.name, "expires_at": s.expires_at.isoformat(), "allow_download": s.allow_download,
                         "locked": locked, "count": None if locked else share_media(s).count()})


@require_POST
@api(login=False)
def share_unlock(request, token):
    s = _share(request, token, need_unlock=False)
    if throttled(request, "shareunlock", 10, 600, token):
        raise ApiError("Trop de tentatives.", 429)
    if not s.password_hash or check_password(str(body(request).get("password", "")), s.password_hash):
        ok = request.session.get("share_ok", [])
        request.session["share_ok"] = ok[-50:] + [token]
        return JsonResponse({"ok": True})
    raise ApiError("Mot de passe incorrect.", 403)


@api(login=False)
def share_items(request, token):
    s = _share(request, token)
    off, lim = max(int(request.GET.get("offset", 0) or 0), 0), 200
    rows = list(share_media(s).order_by("taken_at", "id")[off:off + lim + 1])
    return JsonResponse({"items": [media_json(m, geo=False) for m in rows[:lim]], "has_more": len(rows) > lim})


@api(login=False)
def share_file(request, token, variant, mid):
    s = _share(request, token)
    if throttled(request, "sharefiles", 3000, 600):
        raise ApiError("Trop de requêtes.", 429)
    if variant in ("original", "download") and not s.allow_download:
        raise ApiError("Téléchargement désactivé.", 403)
    m = share_media(s).filter(pk=mid).first()
    if not m:
        raise Http404
    resp = variant_response(request, m, variant, guest=True)
    resp["Cache-Control"] = "private, max-age=300"
    return resp


@api(login=False)
def share_zip(request, token):
    s = _share(request, token)
    if not s.allow_download:
        raise ApiError("Téléchargement désactivé.", 403)
    from .thumbs import stripped_copy
    entries = ((m.name, stripped_copy(m)) for m in share_media(s).order_by("taken_at", "id").iterator())
    return zip_response(entries, f"{s.name or 'partage'}.zip")
