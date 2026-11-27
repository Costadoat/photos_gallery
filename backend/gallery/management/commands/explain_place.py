"""Explique la décision prise pour un ou plusieurs lieux : candidats, regroupements, force de la
correspondance de nom, et verdict. Ne modifie rien, n'interroge pas le réseau.

    gmanage explain_place Japon "Pic du Néouvielle" slovenie
"""
from django.core.management.base import BaseCommand

from gallery import geocode
from gallery.models import Album, Place
from gallery.util import norm


class Command(BaseCommand):
    help = "Montre pourquoi un lieu a été placé, jugé ambigu ou introuvable."

    def add_arguments(self, p):
        p.add_argument("labels", nargs="+", help="libellés ou clés de lieux (la casse et les accents importent peu)")

    def handle(self, *a, **o):
        for aiguille in o["labels"]:
            p = (Place.objects.filter(key=norm(aiguille)).first()
                 or Place.objects.filter(label__iexact=aiguille).first()
                 or Place.objects.filter(label__icontains=aiguille).first())
            if not p:
                self.stdout.write(self.style.WARNING(f"\n=== {aiguille} : aucun lieu de ce nom"))
                continue
            n = Album.objects.filter(place=p).count()
            self.stdout.write(f"\n=== « {p.label} »  (clé « {p.key} », {n} dossier(s))")
            self.stdout.write(f"    état actuel : {p.status}"
                              + (f"  ->  {p.display_name}" if p.display_name else "")
                              + ("   [validé à la main]" if p.manual else ""))
            self.stdout.write(f"    mots cherchés : {geocode._tokens(p.label)}")
            if not p.candidates:
                self.stdout.write("    aucun candidat stocké : rien à expliquer, Nominatim n'a rien renvoyé.")
                continue
            if geocode.stale(p):
                self.stdout.write(self.style.WARNING("    candidats périmés : passez requery_places."))

            tries = sorted(p.candidates, key=lambda r: -float(r.get("importance") or 0))
            groupes = geocode._group(tries)
            scores = [max(geocode._match_len(c, p.label) for c in g) for g in groupes]
            meilleur = max(scores) if scores else 0
            for score, g in zip(scores, groupes):
                tete = g[0]
                marque = "  <-- retenu" if score == meilleur and meilleur else ""
                self.stdout.write(f"    score {score:>3}  importance {float(tete.get('importance') or 0):.3f}"
                                  f"  {len(g)} entrée(s)  {tete['display_name'][:58]}{marque}")
                for c in g:
                    self.stdout.write(f"          mots du candidat : {geocode._tokens(c.get('name') or '')}"
                                      f"   variantes : {len(c.get('names') or [])}")
            retenus = [s for s in scores if s == meilleur and meilleur]
            statut, best = geocode.decide(p.candidates, p.label)
            self.stdout.write(f"    {len(retenus)} candidat(s) à égalité au meilleur score {meilleur}")
            if len(retenus) > 1:
                top, second = sorted((float(g[0].get("importance") or 0) for s, g in zip(scores, groupes)
                                      if s == meilleur), reverse=True)[:2]
                self.stdout.write(f"    écart d'importance entre les deux premiers : {top - second:.3f}"
                                  f"  (il en faut plus de {geocode.IMPORTANCE_GAP} pour trancher)")
            self.stdout.write(self.style.SUCCESS(f"    verdict : {statut}"
                                                 + (f"  ->  {best['display_name'][:58]}" if best else "")))
