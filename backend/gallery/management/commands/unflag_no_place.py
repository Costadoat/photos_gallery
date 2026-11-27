"""Décoche « Ne pas localiser » sur tous les dossiers et recalcule leurs lieux (remise à zéro)."""
from django.core.management.base import BaseCommand

from gallery import geocode, scanner
from gallery.models import Album, Media, Place


class Command(BaseCommand):
    help = "Décoche « Ne pas localiser » sur tous les dossiers, puis recalcule leur lieu et la position de leurs photos"

    def add_arguments(self, p):
        p.add_argument("--dry-run", action="store_true", help="affiche seulement les dossiers concernés")

    def handle(self, *a, **o):
        albums = list(Album.objects.filter(no_place=True).order_by("rel_path"))  # parents d'abord
        self.stdout.write(f"{len(albums)} dossier(s) marqué(s) « non localisé »")
        for al in albums[:50]:
            self.stdout.write(f"  - {al.rel_path}")
        if o["dry_run"] or not albums:
            return
        ok_places, clear = set(), []
        for al in albums:
            al.no_place = False
            scanner.Albums.ensure_place(al, al.parent)  # parent déjà enregistré : l'héritage du lieu se fait comme à un scan
            al.save()
            if al.place_id and al.place.status == Place.OK:
                ok_places.add(al.place_id)
            else:
                clear.append(al.id)
        if clear:
            Media.objects.filter(album_id__in=clear, gps_source="folder").update(lat=None, lon=None, gps_source="")
        for place in Place.objects.filter(id__in=ok_places):
            geocode.apply_place(place)
        pending = Place.objects.filter(status=Place.PENDING, albums__isnull=False).distinct().count()
        self.stdout.write(self.style.SUCCESS(f"Terminé. {pending} lieu(x) seront cherchés par le worker ; "
                                             f"ceux qui sont ambigus apparaîtront dans « Lieux à confirmer »."))
