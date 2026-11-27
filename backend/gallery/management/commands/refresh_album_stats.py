"""Range dans chaque dossier le nombre de médias de son sous-arbre et sa couverture automatique.

À passer une fois après la mise en place des deux champs. Ensuite chaque analyse entretient d'elle-même
les dossiers qu'elle touche, et cette commande ne sert plus qu'à tout reconstruire en cas de doute.

Ces deux valeurs étaient recalculées à chaque ouverture de page, pour chaque vignette : 176 ms par
sous-dossier, soit près d'une minute pour un dossier qui en contient 275.
"""
import time

from django.core.management.base import BaseCommand

from gallery import scanner
from gallery.models import Album


class Command(BaseCommand):
    help = "Recalcule le compteur de médias et la couverture automatique de chaque dossier."

    def add_arguments(self, p):
        p.add_argument("--path", default="", help="ne traiter qu'un dossier et ses descendants (chemin relatif)")

    def handle(self, *a, **o):
        if o["path"]:
            chemins = list(Album.objects.filter(rel_path__startswith=o["path"]).values_list("rel_path", flat=True))
            if not chemins:
                self.stderr.write(f"aucun dossier sous « {o['path']} »")
                return
            self.stdout.write(f"{len(chemins)} dossier(s) sous « {o['path']} »…")
        else:
            chemins = None
            self.stdout.write(f"{Album.objects.count()} dossier(s) à parcourir, comptez quelques minutes…")
        t = time.time()
        n = scanner.refresh_album_stats(paths=chemins)
        self.stdout.write(self.style.SUCCESS(
            f"{n} dossier(s) mis à jour en {time.time() - t:.0f} s."))
