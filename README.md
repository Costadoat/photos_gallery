# Galerie photos familiale

Galerie photos et vidéos auto-hébergée : backend **Django 5** et frontend **React 18 + Vite**. Les médias restent dans une arborescence de dossiers sur le disque, que la galerie analyse : miniatures, lecture des données EXIF, géocodage des lieux à partir des noms de dossier, conversion des vidéos.

Fonctions principales : albums et mosaïque de photos, visionneuse, carte (Leaflet / OpenStreetMap), recherche par lieu, envoi de photos depuis les téléphones, liens de partage, gestion des comptes et page d'administration.

```
backend/    Django (config/, gallery/) — API sous /api, fichiers servis sous /f
frontend/   React 18 + Vite + React Router + Leaflet
```

## Développement

```bash
# Backend
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export GALLERY_DEBUG=1 GALLERY_PHOTOS_ROOT=/chemin/vers/photos GALLERY_DATA_DIR=/tmp/gallery-data
python manage.py migrate
python manage.py setup_gallery          # dossiers de base + comptes
python manage.py runserver              # http://127.0.0.1:8000
python manage.py run_worker             # autre terminal : analyse, miniatures, géocodage

# Frontend
cd frontend
npm install
npm run dev                             # http://localhost:5173, proxy /api et /f vers Django
```

Tests : `python manage.py test gallery`.

## Production

1. `cd frontend && npm ci && npm run build` → `frontend/dist`.
2. Copier `backend/.env.example` en `/etc/gallery/gallery.env` (`chmod 640`), puis le remplir.
3. Lancer Django avec gunicorn (`config.wsgi`) et le worker (`manage.py run_worker`) comme deux services systemd utilisant ce fichier d'environnement (`EnvironmentFile=`).
4. nginx sert le frontend et transmet `/api` et `/f` à gunicorn. Avec `GALLERY_XACCEL=1` (valeur par défaut hors debug), Django contrôle l'accès puis nginx envoie le fichier via `X-Accel-Redirect`.
5. Le journal `GALLERY_AUTH_LOG` peut être surveillé par fail2ban pour bloquer les attaques par force brute sur la connexion.

Dépendances système : `ffmpeg` (vidéos) et `libmysqlclient-dev` (MySQL/MariaDB).

### Principales variables (`.env.example`)

| Variable | Description |
|---|---|
| `GALLERY_SECRET_KEY` | Clé secrète Django (obligatoire hors debug) |
| `GALLERY_ALLOWED_HOSTS`, `GALLERY_SITE_URL` | Domaine(s) et URL publique |
| `GALLERY_PHOTOS_ROOT` | Racine des photos (albums et `telephones/<compte>`) |
| `GALLERY_DATA_DIR` | Miniatures, vidéos converties, cache |
| `GALLERY_DB_*` | Base MySQL/MariaDB |
| `GALLERY_EMAIL_*` | SMTP (réinitialisation des mots de passe) |
| `GALLERY_CONTACT` | Adresse transmise à Nominatim (obligatoire selon sa politique d'usage) |

## Commandes de maintenance

| Commande | Rôle |
|---|---|
| `setup_gallery` | Première installation : dossiers, fichier repère, comptes |
| `run_worker` | Service de fond (analyse, miniatures, géocodage, vidéos) |
| `recompute_places` | Recalcule le lieu de chaque album |
| `redecide_places` | Recalcule le statut des lieux sans interroger Nominatim |
| `requery_places` | Remet des lieux en attente de recherche |
| `explain_place` | Explique pourquoi un lieu a été placé, jugé ambigu ou introuvable |
| `migrate_place_keys` | Recalcule les clés de lieu après un changement de découpage |
| `refresh_album_stats` | Recalcule compteurs et couvertures |
| `unflag_no_place` | Décoche « Ne pas localiser » sur tous les dossiers |

Le géocodage respecte la politique de Nominatim : une requête par seconde au maximum, résultats mis en cache en base.
