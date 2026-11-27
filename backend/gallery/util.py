import datetime as dt
import re
import unicodedata
from typing import NamedTuple
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q

from .models import Album, Media, Setting

TZ = ZoneInfo(settings.TIME_ZONE)
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".tif", ".tiff", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".3gp", ".mts"}
IGNORED_EXT = {".raf", ".raw", ".dng", ".arw", ".cr2", ".cr3", ".nef", ".orf", ".rw2", ".xmp", ".json", ".txt",
               ".db", ".ini", ".pp3", ".thm", ".lrv", ".tmp", ".part", ".nomedia", ".ds_store"}
DIRECT_CODECS = {"h264", "vp8", "vp9", "av1"}  # lisibles par les navigateurs sans conversion
MANUAL_GPS = "manual"  # position d'une photo posée à la main : ni le géocodage ni un rescan ne l'écrasent

DEFAULT_SETTINGS = {
    "exclude_dirs": ["@eaDir", "#recycle", ".stfolder", ".stversions", "lost+found", "Thumbs"],
    "scan_phones_minutes": 5,
    "scan_full_minutes": 120,
}


def get_setting(key):
    row = Setting.objects.filter(key=key).first()
    return row.value if row else DEFAULT_SETTINGS[key]


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.lower()).strip()


# --- Dates dans les noms de dossier --------------------------------------------------------------
class FolderName(NamedTuple):
    """Ce qu'un nom de dossier contient : « 2026-11-15~18 Gourette » -> 15 nov., fin 18 nov., « Gourette »."""
    date: "dt.date | None"
    precision: str            # d, m, y ou "" (aucune date)
    date_end: "dt.date | None"  # dernier jour d'un séjour (« ~18 »), sinon None
    text: str                 # ce qui reste une fois la date retirée


_D = r"[-_.]"
# « jusqu'à » : tilde, esperluette, ou les mots « au » et « à », collés ou non (« 2007-06-18au22 »).
_TO = r"(?:\s*[~&]\s*|\s*au\s*|\s*à\s*)"
# Une fin de plage ne doit jamais mordre sur un mot : ni chiffre, ni lettre juste après
# (« 2005-11-25_1er_soir » n'est pas un séjour, « à 15h » n'est pas le 15).
_END = r"(?!\d)(?![^\W\d_])"
_YMD = rf"(?<!\d)(\d{{4}}){_D}(\d{{1,2}}){_D}(\d{{1,2}})(?!\d)"
# Plages : date de début complète, puis « ~ » et une fin plus ou moins abrégée.
# L'ordre compte : la forme la plus longue doit être essayée en premier.
_YM = rf"(?<!\d)(\d{{4}}){_D}(\d{{1,2}})(?!\d)"
_RANGE_PATTERNS = [
    (re.compile(rf"{_YMD}{_TO}(\d{{4}}){_D}(\d{{1,2}}){_D}(\d{{1,2}}){_END}"), "ymd~ymd"),  # 2026-12-28~2027-01-02
    (re.compile(rf"{_YMD}{_TO}(\d{{1,2}}){_D}(\d{{1,2}}){_END}"), "ymd~md"),                # 2026-11-28~12-02
    (re.compile(rf"{_YMD}{_TO}(\d{{1,2}}){_END}"), "ymd~d"),                                # 2026-11-15~18, 2005-12-11&12
    (re.compile(rf"{_YMD}{_D}(\d{{1,2}}){_END}"), "ymd-d"),                                 # 2008-02-11-12
    (re.compile(rf"{_YM}{_TO}(\d{{4}}){_D}(\d{{1,2}}){_END}"), "ym~ym"),                    # 2026-12~2027-01
    (re.compile(rf"{_YM}{_TO}(\d{{1,2}}){_END}"), "ym~m"),                                  # 2024-03~04
    (re.compile(rf"(?<!\d)((?:19|20)\d\d){_TO}((?:19|20)\d\d){_END}"), "y~y"),              # 2018~2019
    (re.compile(rf"(?<!\d)((?:19|20)\d\d){_D}((?:19|20)\d\d){_END}"), "y-y"),               # 2019-2020
]

_FOLDER_PATTERNS = [
    (re.compile(_YMD), "ymd"),
    (re.compile(rf"(?<!\d)(\d{{1,2}}){_D}(\d{{1,2}}){_D}(\d{{4}})(?!\d)"), "dmy"),
    (re.compile(rf"(?<!\d)(\d{{4}}){_D}(\d{{1,2}})(?!\d)"), "ym"),
    (re.compile(rf"(?<!\d)(\d{{1,2}}){_D}(\d{{4}})(?!\d)"), "my"),
    (re.compile(r"(?<!\d)((?:19|20)\d\d)(?!\d)"), "y"),
]

TOLERANCE_DAYS = {"d": 30, "m": 45, "y": 370}

_TRIM = re.compile(r"^[\s\-,.~]+|[\s\-,.~]+$")


def _date(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _next_month(y, m):
    return (y + (m == 12), m % 12 + 1)


def _end_of_month(y, m):
    if not 1 <= m <= 12:
        return None
    return _date(*_next_month(y, m), 1) - dt.timedelta(days=1)


def _range(g, form):
    """(début, précision, fin) d'une plage de dates, ou None si la forme est illisible.
    Une fin antérieure au début signifie qu'on a changé de mois (« 2026-11-28~02 »)
    ou d'année (« 2026-12-28~01-02 », « 2024-12~01 »)."""
    if form.startswith("ymd"):
        start = _date(int(g[0]), int(g[1]), int(g[2]))
        if not start:
            return None
        if form == "ymd~ymd":
            end = _date(int(g[3]), int(g[4]), int(g[5]))
        elif form == "ymd~md":
            month, day = int(g[3]), int(g[4])
            end = _date(start.year, month, day)
            if not end or end < start:
                end = _date(start.year + 1, month, day)
        else:
            day = int(g[3])
            end = (_date(start.year, start.month, day) if day >= start.day
                   else _date(*_next_month(start.year, start.month), day))
        return start, "d", end
    if form.startswith("ym"):
        start = _date(int(g[0]), int(g[1]), 1)
        if not start:
            return None
        if form == "ym~ym":
            y2, m2 = int(g[2]), int(g[3])
        else:
            m2 = int(g[2])
            y2 = start.year + (m2 < start.month)
        return start, "m", _end_of_month(y2, m2)
    start = _date(int(g[0]), 1, 1)
    return (start, "y", _date(int(g[1]), 12, 31)) if start else None


def _rest(name, lo, hi):
    """Le nom privé de sa date, nettoyé. Vide s'il ne reste que des chiffres ou de la ponctuation."""
    r = (name[:lo] + " " + name[hi:]).replace("_", " ")
    r = _TRIM.sub("", re.sub(r"\s+", " ", r))
    return r if re.search(r"[^\W\d_]", r) else ""


def parse_folder_name(name):
    """« 2026-10-31 Lisbonne » -> (31 oct., 'd', None, 'Lisbonne').
    « 2026-11-15~18 Gourette » -> (15 nov., 'd', 18 nov., 'Gourette'). Sans date : (None, '', None, nom)."""
    for rx, form in _RANGE_PATTERNS:
        for m in rx.finditer(name):
            r = _range(m.groups(), form)
            if not r or r[0].year < 1900:
                continue
            start, precision, end = r
            # Une fin illisible (« ~99 ») est ignorée, mais retirée du texte : le lieu doit rester propre.
            return FolderName(start, precision, end if end and end >= start else None,
                              _rest(name, m.start(), m.end()))
    for rx, form in _FOLDER_PATTERNS:
        for m in rx.finditer(name):
            g = [int(x) for x in m.groups()]
            if form == "ymd": d, p = _date(g[0], g[1], g[2]), "d"
            elif form == "dmy": d, p = _date(g[2], g[1], g[0]), "d"
            elif form == "ym": d, p = _date(g[0], g[1], 1), "m"
            elif form == "my": d, p = _date(g[1], g[0], 1), "m"
            else: d, p = _date(g[0], 1, 1), "y"
            if not d or d.year < 1900:
                continue
            return FolderName(d, p, None, _rest(name, m.start(), m.end()))
    clean = _TRIM.sub("", re.sub(r"\s+", " ", name.replace("_", " ")))
    return FolderName(None, "", None, clean if re.search(r"[^\W\d_]", clean) else "")


_NAME_DT = re.compile(r"(?<!\d)((?:19|20)\d\d)([01]\d)([0-3]\d)[_-]?([0-2]\d)([0-5]\d)([0-5]\d)")


def parse_filename_datetime(filename):
    """IMG_20241031_142355.jpg, PXL_20241031_142355123.mp4 ... -> datetime locale, ou None."""
    m = _NAME_DT.search(filename)
    if not m:
        return None
    try:
        return dt.datetime(*[int(x) for x in m.groups()], tzinfo=TZ)
    except ValueError:
        return None


# --- Recherche ---------------------------------------------------------------------------------------
_MONTHS = {"janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "aout": 8,
           "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12}
_MONTH_RX = re.compile(r"\b(" + "|".join(_MONTHS) + r")\b(?:\s+((?:19|20)\d\d))?")


def _month_range(y, m):
    return dt.date(y, m, 1), dt.date(y + (m == 12), m % 12 + 1, 1)


def parse_query(q):
    """Sépare une saisie libre en mots et en contraintes de date.
    « lisbonne juillet 2023 » -> mots ['lisbonne'], du 2023-07-01 au 2023-08-01 (exclu)."""
    s = norm(q)
    out = {"words": [], "from": None, "to": None, "month": None}

    def grab(rx, fn):
        nonlocal s
        m = rx.search(s)
        if m:
            try:
                fn(m)
            except ValueError:
                return
            s = (s[:m.start()] + " " + s[m.end():])

    def day(y, mo, d):
        out["from"] = dt.date(y, mo, d); out["to"] = out["from"] + dt.timedelta(days=1)

    def mon(y, mo):
        out["from"], out["to"] = _month_range(y, mo)

    grab(re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)"), lambda m: day(int(m[3]), int(m[2]), int(m[1])))
    grab(re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)"), lambda m: day(int(m[1]), int(m[2]), int(m[3])))
    grab(re.compile(r"(?<!\d)(\d{4})-(\d{2})(?!\d)"), lambda m: mon(int(m[1]), int(m[2])))
    grab(re.compile(r"(?<!\d)(\d{1,2})/(\d{4})(?!\d)"), lambda m: mon(int(m[2]), int(m[1])))

    def monthname(m):
        mo = _MONTHS[m[1]]
        if m[2]: mon(int(m[2]), mo)
        else: out["month"] = mo
    grab(_MONTH_RX, monthname)

    def year(m):
        y = int(m[1]); out["from"], out["to"] = dt.date(y, 1, 1), dt.date(y + 1, 1, 1)
    if not out["from"]:
        grab(re.compile(r"(?<!\d)((?:19|20)\d\d)(?!\d)"), year)
    out["words"] = [w for w in re.split(r"[\s,;]+", s) if w]
    return out


def build_search_text(media, album=None):
    album = album or media.album
    parts = [media.name, album.name, album.place.display_name if album.place_id else "", media.description]
    return norm(" ".join(p for p in parts if p))


# --- Droits d'accès ------------------------------------------------------------------------------------
def album_q(user):
    if user.is_superuser:
        return Q()
    return Q(restricted=False) | Q(allowed_users=user) | Q(owner=user)


def visible_albums(user):
    return Album.objects.filter(album_q(user)).distinct()


def visible_media(user):
    if user.is_superuser:
        return Media.objects.all()
    return Media.objects.filter(album_id__in=Album.objects.filter(album_q(user)).values("id"))


def descendants_q(albums, prefix=""):
    """Q sur Media.rel_path pour tous les médias situés sous les dossiers donnés."""
    q = Q(pk__in=[])
    for a in albums:
        q |= Q(**{prefix + "rel_path__startswith": a.rel_path + "/"})
    return q


def share_media(share):
    """Médias accessibles via un lien de partage : sélection + dossiers entiers."""
    return Media.objects.filter(Q(id__in=share.media.values("id")) | descendants_q(share.albums.all()))
