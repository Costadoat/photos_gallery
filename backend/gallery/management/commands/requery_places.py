"""Remet des lieux en attente pour que le worker les réinterroge.

Nécessaire une fois après l'enrichissement des candidats : ceux déjà stockés ne portent ni le nom propre,
ni le genre, ni le rang du lieu, donc la nouvelle règle de décision ne peut rien en faire.

Le worker enchaîne ensuite à une requête par seconde — comptez une demi-heure pour un millier de lieux.
Les lieux choisis ou validés à la main ne sont jamais touchés.
"""
from django.core.management.base import BaseCommand

from gallery import geocode
from gallery.models import Place


class Command(BaseCommand):
    help = "Remet des lieux en attente de recherche. Par défaut, seuls ceux dont les candidats sont périmés."

    def add_arguments(self, p):
        p.add_argument("--all", action="store_true",
                       help="tous les lieux non manuels, même ceux déjà correctement placés")
        p.add_argument("--status", default="", help="n'agir que sur ces états, séparés par des virgules "
                                                   "(ok, ambiguous, notfound)")
        p.add_argument("--dry-run", action="store_true", help="compte seulement, sans rien modifier")

    def handle(self, *a, **o):
        qs = Place.objects.filter(manual=False, albums__isnull=False).distinct()
        if o["status"]:
            etats = [s.strip() for s in o["status"].split(",") if s.strip()]
            inconnus = set(etats) - {Place.OK, Place.AMBIGUOUS, Place.NOTFOUND, Place.PENDING}
            if inconnus:
                self.stderr.write(f"état inconnu : {', '.join(sorted(inconnus))}")
                return
            qs = qs.filter(status__in=etats)
        ids = []
        for p in qs.only("id", "status", "candidates"):
            if o["all"] or geocode.stale(p):
                ids.append(p.id)
        self.stdout.write(f"{len(ids)} lieu(x) à réinterroger, soit environ {len(ids) // 60 + 1} minute(s) "
                          f"de travail pour le worker.")
        if o["dry_run"]:
            self.stdout.write(self.style.WARNING("Simulation : rien n'a été modifié."))
            return
        for i in range(0, len(ids), 500):
            Place.objects.filter(id__in=ids[i:i + 500]).update(status=Place.PENDING)
        self.stdout.write(self.style.SUCCESS(
            "Terminé. Suivez l'avancement dans Administration, ou dans « Lieux à confirmer »."))
