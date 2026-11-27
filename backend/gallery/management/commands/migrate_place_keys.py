"""Met les clés des lieux en accord avec le nouveau découpage des noms de dossier.

À passer UNE SEULE FOIS après la mise à jour du code, et AVANT `recompute_places`.

Pourquoi : un lieu est identifié en base par `key`, la forme normalisée du texte cherché sur la carte.
L'ancien découpage laissait la fin des plages de dates dans ce texte (« 2026-11-15~18 Gourette »
donnait « ~18 Gourette »). Le nouveau donne « Gourette ». Sans cette commande, `recompute_places`
créerait des lieux neufs et abandonnerait les anciens — avec vos corrections dedans.

Deux lieux peuvent se retrouver sur la même clé (« ~18 Gourette » et « ~05 Gourette » deviennent tous
deux « gourette ») : ils sont fusionnés.

Ce qui est préservé, et c'est l'essentiel :
  - un lieu validé à la main (`manual`) garde son libellé, sa position et son statut ;
  - un lieu dont le libellé a été reformulé dans « Lieux à confirmer » (« valencia » pour un dossier
    « Valence », « Musicalarue » pour « luxey ») garde lui aussi tout : on reconnaît ce cas au fait que
    son libellé ne correspond plus au texte du dossier ;
  - seuls les lieux dont le libellé est encore celui du dossier sont remis à chercher.
"""
import datetime as dt
import re
from django.core.management.base import BaseCommand
from django.db import transaction

from gallery import scanner
from gallery.models import Album, Place
from gallery.util import norm, parse_folder_name

# --- Ancienne règle, figée ---------------------------------------------------------------------------
# Elle n'existe plus dans util.py, mais c'est elle qui a produit les clés présentes en base :
# il faut pouvoir la rejouer pour savoir d'où vient chaque lieu.
_OLD_PATTERNS = [
    (re.compile(r"(?<!\d)(\d{4})[-_.](\d{1,2})[-_.](\d{1,2})(?!\d)"), "ymd"),
    (re.compile(r"(?<!\d)(\d{1,2})[-_.](\d{1,2})[-_.](\d{4})(?!\d)"), "dmy"),
    (re.compile(r"(?<!\d)(\d{4})[-_.](\d{1,2})(?!\d)"), "ym"),
    (re.compile(r"(?<!\d)(\d{1,2})[-_.](\d{4})(?!\d)"), "my"),
    (re.compile(r"(?<!\d)((?:19|20)\d\d)(?!\d)"), "y"),
]


def _old_parse(name):
    for rx, form in _OLD_PATTERNS:
        for m in rx.finditer(name):
            g = [int(x) for x in m.groups()]
            try:
                if form == "ymd": d = dt.date(g[0], g[1], g[2])
                elif form == "dmy": d = dt.date(g[2], g[1], g[0])
                elif form == "ym": d = dt.date(g[0], g[1], 1)
                elif form == "my": d = dt.date(g[1], g[0], 1)
                else: d = dt.date(g[0], 1, 1)
            except ValueError:
                continue
            if d.year < 1900:
                continue
            rest = (name[:m.start()] + " " + name[m.end():]).replace("_", " ")
            rest = re.sub(r"^[\s\-,.]+|[\s\-,.]+$", "", re.sub(r"\s+", " ", rest))
            return d, rest if re.search(r"[^\W\d_]", rest) else ""
    clean = name.replace("_", " ").strip()
    return None, clean if re.search(r"[^\W\d_]", clean) else ""


def _query(date, text):
    """La règle de Albums.derive : seuls un dossier daté ou un nom à virgule sont cherchés sur la carte."""
    return text if text and (date or "," in text) else ""


def _old_query(name):
    return _query(*_old_parse(name))


def _new_query(name):
    fn = parse_folder_name(name)
    return _query(fn.date, fn.text)


def _is_auto(place):
    """Vrai si le libellé est encore celui dérivé du nom du dossier, donc jetable sans rien perdre.
    La clé EST la forme normalisée du libellé d'origine : il suffit de les comparer."""
    return norm(place.label) == place.key


def _rank(p):
    """Le meilleur survivant d'une fusion : validé à la main, puis placé, puis reformulé, puis documenté."""
    return (p.manual, p.status == Place.OK, not _is_auto(p), bool(p.candidates), -p.id)


class Command(BaseCommand):
    help = ("Recalcule la clé de chaque lieu d'après le nouveau découpage des noms de dossier, "
            "fusionne les doublons et remet à chercher les lieux dont le texte a changé.")

    def add_arguments(self, p):
        p.add_argument("--dry-run", action="store_true", help="affiche ce qui serait fait, sans rien modifier")

    def handle(self, *a, **o):
        dry = o["dry_run"]
        names = set(Album.objects.filter(kind="album", place_manual=False).values_list("name", flat=True))

        groups = {}                       # nouvelle clé -> (libellé propre, {anciennes clés})
        for name in names:
            new_q, old_q = _new_query(name), _old_query(name)
            if not new_q or norm(old_q) == norm(new_q):
                continue
            groups.setdefault(norm(new_q), (new_q, set()))[1].add(norm(old_q))

        # Garde-fou : un reste de date commence par un nombre détaché (« 02 Florence », « 19 Quiberon »).
        # Un chiffre collé à des lettres est un vrai nom (« 10km de Pontonx », « 40ans Sylvain ») : on l'ignore.
        suspects = sorted(q for q in {_new_query(n) for n in names} if re.match(r"\d{1,4}[\s\-_.]", q))

        renames = merges = to_query = kept = 0
        lines = []
        n_orphans = 0
        with transaction.atomic():
            for new_key, (new_label, old_keys) in sorted(groups.items()):
                places = list(Place.objects.filter(key__in=old_keys | {new_key}))
                if not places:
                    continue
                survivor = max(places, key=_rank)
                losers = [p for p in places if p.id != survivor.id]
                auto = _is_auto(survivor) and not survivor.manual
                dirty = survivor.key != new_key or (auto and survivor.label != new_label)
                if not losers and not dirty:
                    continue                      # déjà migré : la commande est relançable sans dégât

                if survivor.manual:
                    fate = f"validé à la main, « {survivor.label} » et sa position gardés"
                elif not auto:
                    fate = f"reformulé à la main, « {survivor.label} » et son statut gardés"
                else:
                    fate = "à rechercher à nouveau"
                lines.append(f"  {survivor.key:<28} →  {new_key:<24} {fate}"
                             + (f"  (+{len(losers)} fusionné{'s' if len(losers) > 1 else ''})" if losers else ""))
                renames += 1
                merges += len(losers)
                if auto:
                    to_query += 1
                else:
                    kept += 1
                if dry:
                    continue

                if losers:
                    Album.objects.filter(place__in=losers).update(place=survivor)
                    Place.objects.filter(id__in=[p.id for p in losers]).delete()
                survivor.key = new_key
                if auto:
                    # le texte cherché change : tout ce qui en découlait est caduc
                    survivor.label, survivor.status, survivor.candidates = new_label, Place.PENDING, []
                    survivor.lat = survivor.lon = None
                    survivor.display_name = ""
                survivor.save()

            orphans = Place.objects.filter(albums__isnull=True, manual=False)
            n_orphans = orphans.count()
            if not dry and n_orphans:
                orphans.delete()

        for line in lines:
            self.stdout.write(line)
        self.stdout.write(f"\n{renames} clé(s) à changer · {merges} doublon(s) fusionné(s) · "
                          f"{kept} lieu(x) conservé(s) tel quel · {to_query} à rechercher · "
                          f"{n_orphans} orphelin(s) supprimé(s).")
        if suspects:
            self.stdout.write(self.style.WARNING(
                "\nCes textes commencent par un chiffre : le découpage n'a probablement pas tout retiré. "
                "Vérifiez le nom du dossier correspondant avant de continuer."))
            for q in suspects[:20]:
                self.stdout.write(f"  « {q} »")
            if len(suspects) > 20:
                self.stdout.write(f"  … et {len(suspects) - 20} autres")
        if dry:
            self.stdout.write(self.style.WARNING("\nSimulation : rien n'a été modifié."))
            return
        scanner.export_places_file()
        self.stdout.write(self.style.SUCCESS(
            f"Terminé. {to_query} lieu(x) seront réinterrogés (environ 1 par seconde par le worker). "
            f"Lancez maintenant « recompute_places »."))
