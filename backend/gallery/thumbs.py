"""Fichiers dérivés (miniatures, aperçus, vidéos web, copies sans GPS), tous dans DATA_DIR. Jamais dans les originaux."""
import os
import shutil
import subprocess
from pathlib import Path

from django.conf import settings

_FORMATS = {".mp4": "mp4", ".m4v": "mp4", ".mov": "mov", ".mkv": "matroska", ".webm": "webm", ".avi": "avi", ".3gp": "3gp"}


def _shard(kind, mid, ext):
    return Path(settings.DATA_DIR) / kind / str(mid // 1000) / f"{mid}{ext}"


def thumb_path(mid): return _shard("thumbs", mid, ".jpg")
def preview_path(mid): return _shard("preview", mid, ".jpg")
def web_path(mid): return _shard("web", mid, ".mp4")


def delete_derived(mid):
    for p in (thumb_path(mid), preview_path(mid), web_path(mid)):
        try: p.unlink()
        except OSError: pass


def _atomic(path, writer):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        writer(tmp)
        os.replace(tmp, path)
    finally:
        try: tmp.unlink()
        except OSError: pass


def _open_oriented(src, target):
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 300_000_000
    im = Image.open(src)
    if im.format == "JPEG":
        im.draft("RGB", (target * 2, target * 2))  # décodage JPEG réduit : beaucoup plus rapide
    im = ImageOps.exif_transpose(im)
    if im.mode not in ("RGB", "L"):
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            return bg
        im = im.convert("RGB")
    return im


def _save_jpeg(im, path, size, quality):
    from PIL import Image
    im = im.copy()
    im.thumbnail((size, size), Image.LANCZOS)
    _atomic(path, lambda tmp: im.save(tmp, format="JPEG", quality=quality))


def video_frame(src, out, duration):
    t = 1.0 if (duration or 0) > 2 else 0.0
    for ss in (t, 0.0):
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(ss), "-i", src, "-frames:v", "1",
                            "-vf", f"scale='min({settings.THUMB_SIZE},iw)':-2", "-q:v", "4", "-f", "mjpeg", str(out)],
                           capture_output=True, timeout=120)
        if r.returncode == 0 and Path(out).exists() and Path(out).stat().st_size > 0:
            return
    raise RuntimeError(r.stderr.decode("utf-8", "replace")[-300:] or "image de la vidéo introuvable")


def make_thumb(mid, src, kind, duration=None):
    """Sans accès à la base (utilisable dans un thread). Renvoie (statut, erreur)."""
    try:
        if kind == "V":
            _atomic(thumb_path(mid), lambda tmp: video_frame(src, tmp, duration))
        else:
            _save_jpeg(_open_oriented(src, settings.THUMB_SIZE), thumb_path(mid), settings.THUMB_SIZE, 80)
        return 1, ""
    except Exception as exc:  # noqa
        return 2, str(exc)[:300]


def make_preview(mid, src):
    p = preview_path(mid)
    if not p.exists():
        _save_jpeg(_open_oriented(src, settings.PREVIEW_SIZE), p, settings.PREVIEW_SIZE, 85)
    return p


def transcode(mid, src):
    """MP4 H.264 léger pour les navigateurs. Basse priorité (nice) pour ne pas gêner le reste du Pi."""
    def run(tmp):
        cmd = ["nice", "-n", "19", "ffmpeg", "-y", "-v", "error", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-threads", "3",
               "-vf", "scale='min(1920,iw)':-2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
               "-map_metadata", "-1", "-movflags", "+faststart", "-f", "mp4", str(tmp)]
        r = subprocess.run(cmd, capture_output=True, timeout=6 * 3600)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode("utf-8", "replace")[-300:])
    _atomic(web_path(mid), run)


def stripped_copy(media):
    """Copie sans coordonnées GPS pour les invités. L'original n'est jamais touché."""
    src = Path(settings.PHOTOS_ROOT) / media.rel_path
    ext = src.suffix.lower()
    dst = Path(settings.DATA_DIR) / "public" / str(media.id // 1000) / f"{media.id}-{int(media.mtime)}{ext}"
    if dst.exists():
        return dst
    if media.kind == "P" and ext not in (".jpg", ".jpeg"):
        return src  # PNG/WebP/GIF : pas de bloc GPS EXIF courant
    def write(tmp):
        if media.kind == "P":
            import piexif
            shutil.copyfile(src, tmp)
            try:
                d = piexif.load(str(tmp))
                d["GPS"], d["thumbnail"] = {}, None
                piexif.insert(piexif.dump(d), str(tmp))
            except Exception:  # noqa — EXIF atypique : on retire tout le bloc EXIF plutôt que de laisser le GPS
                piexif.remove(str(tmp))
        else:
            r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-map", "0", "-c", "copy",
                                "-map_metadata", "-1", "-f", _FORMATS.get(ext, "mp4"), str(tmp)],
                               capture_output=True, timeout=3600)
            if r.returncode != 0:
                raise RuntimeError(r.stderr.decode("utf-8", "replace")[-300:])
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp{ext}")
    try:
        write(tmp)
        os.replace(tmp, dst)
    finally:
        try: tmp.unlink()
        except OSError: pass
    return dst
