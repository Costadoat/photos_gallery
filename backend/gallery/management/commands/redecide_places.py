"""Rejoue la règle de décision sur les candidats déjà stockés, sans toucher au réseau.

Sert à régler la règle : on modifie `decide()` dans geocode.py, on lance cette commande, et on voit en
quelques secondes combien de lieux basculent — au lieu d'attendre une demi-heure de réinterrogation.

Les lieux validés à la main ne sont jamais touchés. Ceux dont les candidats datent d'avant l'enrichissement
sont ignorés : il faut passer `requery_places` pour eux.
"""
from collections import Counter

from django.core.management.base import BaseCommand

from gallery import geocode
from gallery.models import Place


class Command(BaseCommand):
    help = "Recalcule le statut des lieux à partir des candidats déjà stockés, sans interroger Nominatim."

    def add_arguments(self, p):
        p.add_argument("--dry-run", action="store_true", help="affiche les changements sans les enregistrer")
        p.add_argument("--show", type=int, default=30, help="nombre de changements détaillés à afficher")

    def handle(self, *a, **o):
        avant, apres = Counter(), Counter()
        perimes = manuels = 0
        lignes = []
        for p in Place.objects.filter(albums__isnull=False).distinct():
            avant[p.status] += 1
            if p.manual:
                manuels += 1
                apres[p.status] += 1
                continue
            if geocode.stale(p):
                perimes += 1
                apres[p.status] += 1
                continue
            ancien = p.status
            statut, best = geocode.decide(p.candidates, p.label)
            apres[statut] += 1
            if statut != ancien:
                lignes.append(f"  {ancien:<10} → {statut:<10} « {p.label} »"
                              + (f"   {best['display_name'][:70]}" if best else ""))
            if not o["dry_run"]:
                geocode.redecide(p)

        for ligne in lignes[:o["show"]]:
            self.stdout.write(ligne)
        if len(lignes) > o["show"]:
            self.stdout.write(f"  … et {len(lignes) - o['show']} autres changements")

        def ligne(c):
            return " · ".join(f"{c.get(s, 0)} {s}" for s in (Place.OK, Place.AMBIGUOUS, Place.NOTFOUND, Place.PENDING))
        self.stdout.write(f"\navant : {ligne(avant)}")
        self.stdout.write(f"après : {ligne(apres)}")
        self.stdout.write(f"{len(lignes)} changement(s) · {manuels} lieu(x) manuel(s) préservé(s) · "
                          f"{perimes} non rejouable(s) : sans candidats, ou candidats périmés")
        if o["dry_run"]:
            self.stdout.write(self.style.WARNING("Simulation : rien n'a été modifié."))
