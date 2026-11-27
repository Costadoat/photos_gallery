"""Géocodage des noms de lieux avec Nominatim (OpenStreetMap). 1 requête/seconde maximum, résultats mis en cache en base.

Politique d'usage : https://operations.osmfoundation.org/policies/nominatim/ — une requête par seconde au maximum,
un User-Agent descriptif obligatoire, ni géocodage en masse ni recherche par autocomplétion.
"""
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.core.cache import cache

from .models import Album, Media, Place
from .util import build_search_text, norm

URL = "https://nominatim.openstreetmap.org/search"

LOCK = "nominatim-lock"        # un seul appel à la fois, partagé entre le worker et le site
WAITING = "nominatim-waiting"  # une recherche interactive attend : le worker lui laisse la place
SAME_PLACE_KM = 20             # en dessous, deux candidats désignent le même endroit
IMPORTANCE_GAP = 0.2           # écart requis pour trancher entre deux homonymes


class GeocodeError(Exception):
    """Erreur de géocodage avec un message lisible (affiché sur le site et dans Administration > Erreurs)."""


def _throttle(interactive=False):
    """Attend son tour. Une recherche interactive se signale et passe devant le travail de fond :
    le worker finit la requête en cours puis s'efface le temps qu'il faut."""
    if interactive:
        cache.set(WAITING, 1, 30)
    try:
        while True:
            if not interactive and cache.get(WAITING):
                time.sleep(0.2)       # quelqu'un attend devant l'écran : il est servi d'abord
                continue
            if cache.add(LOCK, 1, 1.1):
                return
            time.sleep(0.1)
    finally:
        if interactive:
            cache.delete(WAITING)


def _bbox(d):
    """Nominatim : boundingbox = [sud, nord, ouest, est] en texte -> [[sud, ouest], [nord, est]] pour Leaflet."""
    try:
        s, n, w, e = (float(x) for x in d["boundingbox"])
        return [[s, w], [n, e]]
    except (KeyError, ValueError, TypeError):
        return None


# Les clés à retenir d'abord. L'ordre compte : un pays porte des dizaines de traductions classées
# alphabétiquement, et plafonner sans trier reléguait « name:fr » au-delà de la limite — « Japon »
# disparaissait des variantes du Japon, dont le premier nom est en japonais.
_NAME_KEYS = ("name", "name:fr", "name:en", "int_name", "official_name", "official_name:fr",
              "short_name", "short_name:fr", "alt_name", "alt_name:fr", "old_name")
_MAX_NAMES = 12


def _names(d):
    """Toutes les façons de nommer le lieu. Indispensable : avec accept-language=fr, Nominatim renvoie
    « Valence » pour Valencia et « Murcie » pour Murcia — un dossier nommé « valencia » ne correspondait
    donc plus au bon candidat, mais correspondait parfaitement à Valencia County, au Nouveau-Mexique."""
    nd = d.get("namedetails") or {}
    vus, out = set(), []

    def ajoute(valeur):
        for part in str(valeur or "").split(";"):
            part = part.strip()
            if part and part.lower() not in vus:
                vus.add(part.lower())
                out.append(part)

    for k in _NAME_KEYS:
        if nd.get(k):
            ajoute(nd[k])
    for k, v in nd.items():                       # puis les autres langues, s'il reste de la place
        if len(out) >= _MAX_NAMES:
            break
        if k.startswith(("name:", "alt_name:")):
            ajoute(v)
    if not out:
        out = [d.get("name") or d["display_name"].split(",")[0].strip()]
    return out[:_MAX_NAMES]


def _candidate(d):
    """Ce qu'on garde d'un résultat. Les noms, le genre et le rang servent à décider ;
    les conserver permet de rejouer la décision sans réinterroger Nominatim."""
    addr = d.get("address") or {}
    noms = _names(d)
    return {"display_name": d["display_name"], "name": noms[0], "names": noms,
            "lat": float(d["lat"]), "lon": float(d["lon"]), "importance": float(d.get("importance") or 0),
            "class": d.get("class", ""), "type": d.get("type", ""), "addresstype": d.get("addresstype", ""),
            "rank": int(d.get("place_rank") or 30), "cc": addr.get("country_code", ""), "bbox": _bbox(d)}


def search(query, limit=5, interactive=False, countrycodes=""):
    _throttle(interactive)
    q = {"q": query, "format": "jsonv2", "limit": limit, "accept-language": "fr",
         "addressdetails": 1, "namedetails": 1}
    if countrycodes:
        q["countrycodes"] = countrycodes
    params = urllib.parse.urlencode(q)
    req = urllib.request.Request(f"{URL}?{params}", headers={"User-Agent": f"galerie-famille/1.0 ({settings.NOMINATIM_CONTACT})"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        hint = {403: " (refusé : renseignez une vraie adresse mail dans GALLERY_CONTACT)",
                429: " (trop de requêtes : réessayez dans une minute)"}.get(e.code, "")
        raise GeocodeError(f"Nominatim a répondu HTTP {e.code}{hint}") from e
    except (urllib.error.URLError, OSError) as e:
        raise GeocodeError(f"Le serveur ne peut pas joindre nominatim.openstreetmap.org : {getattr(e, 'reason', e)}") from e
    except ValueError as e:
        raise GeocodeError("Réponse illisible de Nominatim") from e
    return [_candidate(d) for d in data]


# --- Décision -----------------------------------------------------------------------------------------
_ABBR = {"st": "saint", "ste": "sainte", "sts": "saints", "mt": "mont", "pte": "pointe"}

# Mots qui ne désignent personne : « Pic » attrape n'importe quel pic du monde, « Petite mer » n'importe
# quelle petite mer. Une correspondance qui ne repose que sur eux n'est pas une preuve.
_GENERIC = {
    "a", "au", "aux", "bas", "basse", "cap", "centre", "chemin", "col", "cols", "crete", "cretes", "d",
    "de", "des", "du", "est", "etang", "grand", "grande", "gorges", "haut", "haute", "hourquette", "ile",
    "iles", "l", "la", "lac", "lacs", "le", "les", "mer", "mont", "monts", "nord", "ouest", "petit",
    "petite", "pic", "pics", "place", "plage", "pointe", "pont", "port", "puerto", "punta", "puntas",
    "maison", "piscine", "refuge", "route", "rue", "saint", "sainte", "soum", "sommet", "sommets",
    "sud", "sur", "vallee", "vieille", "vieux",
}

# Ce qu'un album de photos ne désigne jamais : une route, une boutique, une agence. Nominatim les propose
# volontiers faute de mieux — « Agence des Lacs » pour « Lacs d'Arjuzanx ».
_IGNORED_CLASSES = {"barrier", "craft", "highway", "man_made", "office", "shop"}


# Mots de liaison : ils varient d'une écriture à l'autre (« Pic du Néouvielle » contre « Pic de
# Néouvielle », « Aquarium Biarritz » contre « Aquarium de Biarritz ») et ne portent aucun sens.
_FILLER = {"a", "au", "aux", "d", "de", "des", "du", "en", "et", "l", "la", "le", "les", "sur",
           "of", "the"}


def _tokens(s):
    """Mots porteurs de sens : sans accents, sans casse, « St » rendu à « Saint », liaisons retirées."""
    mots = [_ABBR.get(w, w) for w in re.split(r"[^0-9a-z]+", norm(s)) if w]
    return [w for w in mots if w not in _FILLER]


def _match_len(candidate, query):
    """Force de la correspondance : nombre de lettres des mots communs au nom du candidat et au texte
    cherché. On compare des ensembles de mots, sans exiger ni l'ordre ni la contiguïté — le bon candidat
    s'appelle souvent « Pico de Peyrelue o Peiralun », « Hourquette du Mont Agut » ou « Deba eta Zumaia
    arteko marearteko zabalgunea », avec le mot générique traduit et les mots porteurs dispersés.

    Il faut au moins un mot porteur en commun : « Pic » tout seul attrape n'importe quel pic du monde,
    « Petite mer » n'importe quelle petite mer. Zéro quand rien ne correspond."""
    q = set(_tokens(query))
    if not q or candidate.get("class") in _IGNORED_CLASSES:
        return 0
    # Le début du display_name est le nom dans la langue demandée : il rattrape les candidats stockés
    # avant la correction du plafond, et sert de secours aux candidats d'avant l'enrichissement.
    noms = list(candidate.get("names") or [candidate.get("name") or ""])
    tete = (candidate.get("display_name") or "").split(",")[0].strip()
    if tete and tete not in noms:
        noms.append(tete)
    meilleur = 0
    for nom in noms:
        commun = q & set(_tokens(nom))
        if not commun - _GENERIC:
            continue                      # rien que des mots génériques : ce n'est pas une preuve
        meilleur = max(meilleur, sum(len(w) for w in commun))
    return meilleur


def _km(a, b):
    """Distance approximative entre deux candidats, suffisante pour savoir s'ils désignent le même endroit."""
    try:
        dlat = float(a["lat"]) - float(b["lat"])
        dlon = (float(a["lon"]) - float(b["lon"])) * math.cos(math.radians((float(a["lat"]) + float(b["lat"])) / 2))
    except (KeyError, TypeError, ValueError):
        return None
    return math.hypot(dlat, dlon) * 111.0


def _group(results):
    """Regroupe les candidats qui désignent le même endroit. Nominatim renvoie souvent « Paris » trois fois —
    la commune, le département, l'arrondissement — avec des importances voisines : ce n'est pas une ambiguïté."""
    groups = []
    for r in results:
        for g in groups:
            d = _km(g[0], r)
            if d is not None and d <= SAME_PLACE_KM:
                g.append(r)
                break
        else:
            groups.append([r])
    return groups


def decide(results, query=""):
    """(statut, résultat retenu).

    Dans l'ordre : on regroupe les candidats qui désignent le même endroit, on retient celui dont le nom se
    retrouve dans le texte cherché, et entre homonymes on prend celui qui est nettement plus connu. Faute de
    quoi on ne devine pas. Même un candidat unique doit porter le nom cherché : Nominatim propose toujours
    quelque chose, et « Pic Adam » à La Réunion n'est pas une réponse à « Pic Sanctus ».
    Il n'y a volontairement plus de seuil absolu d'importance : il écartait tous les sommets et tous les cols,
    qui n'ont pas d'article Wikipédia et dont l'importance est donc proche de zéro."""
    if not results:
        return Place.NOTFOUND, None
    # L'ordre de Nominatim n'est pas garanti décroissant : on le force, sans quoi la comparaison
    # d'importance entre homonymes peut conclure à l'envers.
    results = sorted(results, key=lambda r: -float(r.get("importance") or 0))
    groups = _group(results)
    scored = [(max(_match_len(c, query) for c in g), g) for g in groups]
    best = max(s for s, _ in scored)
    if not best:
        return Place.AMBIGUOUS, None          # aucun candidat ne porte le nom cherché : on demande
    named = [g for s, g in scored if s == best]
    if len(named) == 1:
        return Place.OK, named[0][0]
    top, second = named[0][0], named[1][0]    # homonymes : Paris en France ou au Texas
    if top.get("importance", 0) - second.get("importance", 0) > IMPORTANCE_GAP:
        return Place.OK, top
    return Place.AMBIGUOUS, None


# --- Pays ---------------------------------------------------------------------------------------------
# Nominatim renvoie pour un pays le centre géométrique de ses frontières : en plein désert pour l'Égypte,
# en mer pour un archipel. Pour un album, la capitale est un point bien plus parlant. Le nom affiché reste
# celui du pays. Un pays absent de cette table garde le point de Nominatim.
_CAPITALS = {
    "ad": "Andorre-la-Vieille", "ae": "Abou Dabi", "ar": "Buenos Aires", "at": "Vienne", "au": "Canberra",
    "be": "Bruxelles", "bj": "Porto-Novo", "bg": "Sofia", "bo": "La Paz", "br": "Brasilia", "ca": "Ottawa", "ch": "Berne",
    "cl": "Santiago", "cn": "Pékin", "co": "Bogota", "cu": "La Havane", "cz": "Prague", "de": "Berlin",
    "dk": "Copenhague", "dz": "Alger", "ee": "Tallinn", "eg": "Le Caire", "es": "Madrid", "fi": "Helsinki",
    "fr": "Paris", "gb": "Londres", "gr": "Athènes", "hr": "Zagreb", "hu": "Budapest", "id": "Jakarta",
    "ie": "Dublin", "in": "New Delhi", "is": "Reykjavik", "it": "Rome", "jo": "Amman", "jp": "Tokyo",
    "ke": "Nairobi", "kh": "Phnom Penh", "kr": "Séoul", "lk": "Colombo", "lt": "Vilnius", "lu": "Luxembourg",
    "lv": "Riga", "ma": "Rabat", "mc": "Monaco", "mt": "La Valette", "mu": "Port-Louis", "mx": "Mexico",
    "my": "Kuala Lumpur", "nl": "Amsterdam", "no": "Oslo", "nz": "Wellington", "pe": "Lima", "pl": "Varsovie",
    "pt": "Lisbonne", "ro": "Bucarest", "rs": "Belgrade", "se": "Stockholm", "sg": "Singapour",
    "si": "Ljubljana", "sk": "Bratislava", "sn": "Dakar", "th": "Bangkok", "tn": "Tunis", "tr": "Ankara",
    "us": "Washington", "uy": "Montevideo", "uz": "Tachkent", "vn": "Hanoï", "za": "Pretoria",
}


def _point(best, query_ok=True):
    """Les coordonnées à retenir pour un candidat : sa capitale s'il s'agit d'un pays, sinon son point.
    Le point de la capitale est mémorisé dans le candidat, pour que rejouer la décision reste hors ligne."""
    if best.get("addresstype") == "country":
        cache_cap = best.get("capital")
        if cache_cap:
            return cache_cap[0], cache_cap[1]
        cc = (best.get("cc") or "").lower()
        capitale = _CAPITALS.get(cc)
        if capitale and query_ok:
            try:
                r = search(capitale, limit=1, countrycodes=cc)
            except GeocodeError:
                r = []
            if r:
                best["capital"] = [r[0]["lat"], r[0]["lon"]]
                return r[0]["lat"], r[0]["lon"]
    return best["lat"], best["lon"]


def stale(place):
    """Vrai si les candidats stockés datent d'avant le dernier enrichissement : il faut réinterroger,
    la décision ne peut pas être rejouée sur eux."""
    return not place.candidates or any("names" not in c for c in place.candidates)


# --- Application ---------------------------------------------------------------------------------------
def resolve(place):
    place.candidates = search(place.label)
    status, best = decide(place.candidates, place.label)
    place.status = status
    if best:
        place.lat, place.lon = _point(best)
        place.display_name = best["display_name"]
    place.save()
    if status == Place.OK:
        apply_place(place)


def redecide(place):
    """Rejoue la décision sur les candidats déjà stockés, sans réseau. Renvoie True si quelque chose a changé.
    Permet de régler la règle en quelques secondes au lieu d'une demi-heure de requêtes."""
    if place.manual:
        return False                          # choisi à la main : jamais remis en cause
    if stale(place):
        return False                          # candidats d'avant l'enrichissement : il faut réinterroger
    before = (place.status, place.lat, place.lon)
    status, best = decide(place.candidates, place.label)
    place.status = status
    if best:
        place.lat, place.lon = _point(best, query_ok=False)   # hors ligne : pas de requête ici
        place.display_name = best["display_name"]
    elif status != Place.OK:
        place.lat = place.lon = None
        place.display_name = ""
    if (place.status, place.lat, place.lon) == before:
        return False
    place.save()
    if status == Place.OK:
        apply_place(place)
    return True


def refresh_search_text(albums):
    """Réécrit le texte de recherche des médias de ces dossiers : le nom du lieu y figure."""
    for a in albums:
        batch = []
        for m in Media.objects.filter(album=a).only("id", "name", "description", "search_text"):
            m.search_text = build_search_text(m, a)
            batch.append(m)
            if len(batch) >= 500:
                Media.objects.bulk_update(batch, ["search_text"]); batch = []
        if batch:
            Media.objects.bulk_update(batch, ["search_text"])


def apply_place(place):
    """Donne aux médias sans GPS propre la position du lieu, et met à jour la recherche."""
    albums = Album.objects.filter(place=place)
    Media.objects.filter(album__in=albums, gps_source__in=["", "folder"]).update(
        lat=place.lat, lon=place.lon, gps_source="folder")
    refresh_search_text(albums.select_related("place"))
