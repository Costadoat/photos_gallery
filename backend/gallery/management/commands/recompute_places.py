"""Recalcule les lieux de tous les albums selon la règle actuelle (et peut décocher tous les « non localisé »)."""
import os

from django.core.management.base import BaseCommand

from gallery import geocode, scanner
from gallery.models import Album, Media, Place


class Command(BaseCommand):
    help = ("Recalcule le lieu de chaque album : dossier daté = lieu cherché d'après son nom, dossier de classement = "
            "hérite du parent. Avec --unflag-all, décoche aussi « Ne pas localiser » partout.")

    def add_arguments(self, p):
        p.add_argument("--unflag-all", action="store_true", help="décoche « Ne pas localiser » sur tous les dossiers")
        p.add_argument("--dry-run", action="store_true", help="affiche ce qui serait fait, sans rien modifier")

    def handle(self, *a, **o):
        albums = list(Album.objects.filter(kind="album").order_by("rel_path"))  # un parent précède toujours ses sous-dossiers
        by_path = {al.rel_path: al for al in albums}
        flagged = sum(1 for al in albums if al.no_place)
        own = []
        for al in albums:
            if o["unflag_all"]:
                al.no_place = False
            scanner.Albums.derive(al)
            if al.place_query and not al.no_place:
                own.append(al)
        self.stdout.write(f"{len(albums)} dossiers · {flagged} marqués « non localisé »"
                          f"{' (seront décochés)' if o['unflag_all'] else ''}")
        self.stdout.write(f"{len(own)} dossiers auront un lieu cherché d'après leur nom, par exemple :")
        for al in own[:25]:
            self.stdout.write(f"  - {al.rel_path.removeprefix('albums/')}  →  « {al.place_query} »")
        self.stdout.write("Les autres dossiers (classement) héritent du lieu de leur dossier parent, s'il en a un.")
        if o["dry_run"]:
            return
        ok_places, clear = set(), []
        for al in albums:
            parent = by_path.get(os.path.dirname(al.rel_path))
            scanner.Albums.ensure_place(al, parent)
            al.save()
            if al.place_id and al.place.status == Place.OK:
                ok_places.add(al.place_id)
            else:
                clear.append(al.id)
        for i in range(0, len(clear), 500):
            Media.objects.filter(album_id__in=clear[i:i + 500], gps_source="folder").update(lat=None, lon=None, gps_source="")
        for place in Place.objects.filter(id__in=ok_places):
            geocode.apply_place(place)
        pending = Place.objects.filter(status=Place.PENDING, albums__isnull=False).distinct().count()
        self.stdout.write(self.style.SUCCESS(
            f"Terminé. {pending} lieu(x) vont être cherchés par le worker (environ 1 par seconde). "
            f"Les ambigus ou introuvables apparaîtront dans « Lieux à confirmer »."))
