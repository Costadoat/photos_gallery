"""Première installation : crée les comptes et les dossiers de base."""
import getpass
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from gallery.scanner import MARKER


class Command(BaseCommand):
    help = "Crée les dossiers (albums, telephones/<compte>), le fichier repère et les comptes Renaud (admin) et Emma"

    def add_arguments(self, p):
        p.add_argument("--no-input", action="store_true")

    def handle(self, *a, **o):
        U = get_user_model()
        root = Path(settings.PHOTOS_ROOT)
        for sub in (settings.ALBUMS_DIR, f"{settings.PHONES_DIR}/renaud", f"{settings.PHONES_DIR}/emma"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        (root / MARKER).touch()
        for username, first, admin in (("renaud", "Renaud", True), ("emma", "Emma", False)):
            if U.objects.filter(username=username).exists():
                self.stdout.write(f"{username} existe déjà")
                continue
            pwd = "changez-moi-vite" if o["no_input"] else getpass.getpass(f"Mot de passe pour {first} : ")
            u = U.objects.create_user(username, password=pwd, first_name=first, is_superuser=admin, is_staff=admin)
            self.stdout.write(f"compte {username} créé")
        self.stdout.write("Terminé. Lancez le worker puis une analyse complète depuis la page Administration.")
