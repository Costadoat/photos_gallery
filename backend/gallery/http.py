import functools
import json
import mimetypes
import os
import re
import time
import zipfile
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.core.cache import cache
from django.http import Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.utils.http import content_disposition_header


class ApiError(Exception):
    def __init__(self, msg, status=400):
        self.msg, self.status = msg, status


def api(login=True, admin=False):
    def deco(fn):
        @functools.wraps(fn)
        def wrap(request, *a, **kw):
            if login and not request.user.is_authenticated:
                return JsonResponse({"error": "auth"}, status=401)
            if admin and not request.user.is_superuser:
                return JsonResponse({"error": "forbidden"}, status=403)
            try:
                return fn(request, *a, **kw)
            except Http404:
                return JsonResponse({"error": "not_found"}, status=404)
            except ApiError as e:
                return JsonResponse({"error": e.msg}, status=e.status)
        return wrap
    return deco


def body(request):
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        raise ApiError("JSON invalide")


def client_ip(request):
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR", "?")


def throttled(request, scope, limit, window, extra=""):
    """Vrai si l'adresse a dépassé `limit` appels en `window` secondes (compteur par scope)."""
    key = f"thr:{scope}:{client_ip(request)}:{extra}"
    cache.add(key, 0, window)
    try:
        return cache.incr(key) > limit
    except ValueError:
        return False


# --- Sérialisation ------------------------------------------------------------------------------------
def media_json(m, geo=True):
    d = {"id": m.id, "name": m.name, "k": m.kind, "w": m.width, "h": m.height, "day": m.day.isoformat() if m.day else None,
         "t": m.taken_at.isoformat() if m.taken_at else None, "d": m.duration}
    if geo:
        d["lat"], d["lon"] = m.lat, m.lon
    return d


def user_json(u):
    return {"id": u.id, "username": u.username, "first_name": u.first_name, "email": u.email,
            "is_admin": u.is_superuser, "is_active": u.is_active}


# --- Service de fichiers --------------------------------------------------------------------------------
def internal_url(path):
    path = Path(path)
    for root, prefix in ((settings.PHOTOS_ROOT, "/_protected/photos/"), (settings.DATA_DIR, "/_protected/data/")):
        try:
            return prefix + quote(str(path.relative_to(root)))
        except ValueError:
            continue
    raise Http404


def serve_file(request, path, name=None, download=False, max_age=86400):
    path = Path(path)
    if not path.is_file():
        raise Http404
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if settings.USE_XACCEL:  # nginx envoie le fichier (Range, cache) après le contrôle d'accès de Django
        resp = HttpResponse()
        resp["X-Accel-Redirect"] = internal_url(path)
        resp["Content-Type"] = ctype
    else:
        resp = _ranged(request, path, ctype)
    resp["Cache-Control"] = f"private, max-age={max_age}"
    if download or name:
        resp["Content-Disposition"] = content_disposition_header(download, name or path.name)
    return resp


def _ranged(request, path, ctype):
    size = path.stat().st_size
    m = re.match(r"bytes=(\d*)-(\d*)", request.headers.get("Range", ""))
    start, end, status = 0, size - 1, 200
    if m and (m[1] or m[2]):
        start = int(m[1]) if m[1] else max(size - int(m[2]), 0)
        end = min(int(m[2]), size - 1) if m[1] and m[2] else size - 1
        status = 206

    def chunks():
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                data = f.read(min(1 << 20, left))
                if not data:
                    break
                left -= len(data)
                yield data
    resp = StreamingHttpResponse(chunks(), status=status, content_type=ctype)
    resp["Accept-Ranges"] = "bytes"
    resp["Content-Length"] = str(end - start + 1)
    if status == 206:
        resp["Content-Range"] = f"bytes {start}-{end}/{size}"
    return resp


# --- ZIP en flux : rien n'est construit en mémoire, quelle que soit la taille du dossier --------------------
class _Sink:
    def __init__(self): self.buf = []
    def write(self, b): self.buf.append(bytes(b)); return len(b)
    def flush(self): pass
    def take(self): d = b"".join(self.buf); self.buf = []; return d


def zip_stream(entries):
    """entries : itérable de (nom dans le zip, chemin du fichier)."""
    sink = _Sink()
    zf = zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED, allowZip64=True)
    used = set()
    for arc, path in entries:
        base, n = arc, 1
        while arc in used:
            stem, ext = os.path.splitext(base)
            arc, n = f"{stem} ({n}){ext}", n + 1
        used.add(arc)
        try:
            mt = time.localtime(max(os.stat(path).st_mtime, 315532800))[:6]
            f = open(path, "rb")
        except OSError:
            continue
        zi = zipfile.ZipInfo(arc, date_time=mt)
        zi.compress_type = zipfile.ZIP_STORED
        with f, zf.open(zi, "w", force_zip64=True) as dest:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                dest.write(chunk)
                data = sink.take()
                if data:
                    yield data
        yield sink.take()
    zf.close()
    yield sink.take()


def zip_response(entries, filename):
    resp = StreamingHttpResponse(zip_stream(entries), content_type="application/zip")
    resp["Content-Disposition"] = content_disposition_header(True, filename)
    resp["X-Accel-Buffering"] = "no"
    return resp
