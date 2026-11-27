import secrets
from django.conf import settings
from django.db import models

User = settings.AUTH_USER_MODEL


def new_token():
    # Fonction appelée à chaque création (l'ancien site évaluait l'identifiant une seule fois au démarrage).
    return secrets.token_urlsafe(32)


class Place(models.Model):
    """Lieu géocodé à partir d'un nom de dossier. Un lieu est partagé par tous les dossiers de même nom."""
    OK, AMBIGUOUS, NOTFOUND, PENDING = "ok", "ambiguous", "notfound", "pending"
    key = models.CharField(max_length=255, unique=True)       # requête normalisée
    label = models.CharField(max_length=255)                  # requête telle qu'écrite
    display_name = models.CharField(max_length=500, blank=True)
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=10, default=PENDING, db_index=True)
    candidates = models.JSONField(default=list, blank=True)
    manual = models.BooleanField(default=False)


class Album(models.Model):
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="children")
    name = models.CharField(max_length=255)
    rel_path = models.CharField(max_length=500, unique=True)
    kind = models.CharField(max_length=5, default="album")    # album | phone
    owner = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="phone_albums")
    date = models.DateField(null=True, blank=True)
    date_end = models.DateField(null=True, blank=True)           # dernier jour d'un séjour (« 2026-11-15~18 »)
    date_precision = models.CharField(max_length=1, blank=True)  # d, m ou y
    place_query = models.CharField(max_length=255, blank=True)  # texte cherché sur la carte (vide = dossier de classement)
    place_manual = models.BooleanField(default=False)            # lieu saisi à la main dans les propriétés
    place = models.ForeignKey(Place, null=True, blank=True, on_delete=models.SET_NULL, related_name="albums")
    description = models.TextField(blank=True)
    cover = models.ForeignKey("Media", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # couverture choisie (vide = automatique)
    # Calculés pendant l'analyse, pas à l'affichage : les recalculer à chaque ouverture coûtait 176 ms
    # par vignette, soit près d'une minute pour un dossier de 275 sous-dossiers.
    media_count = models.PositiveIntegerField(default=0)                 # médias de tout le sous-arbre
    search_text = models.TextField(blank=True)                           # son nom et ceux de ses parents
    cover_auto = models.ForeignKey("Media", null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")                     # couverture automatique
    no_place = models.BooleanField(default=False)  # « ne pas localiser » : pas de lieu ni de position issus du dossier
    restricted = models.BooleanField(default=False)
    allowed_users = models.ManyToManyField(User, blank=True, related_name="allowed_albums")


class Media(models.Model):
    PHOTO, VIDEO = "P", "V"
    album = models.ForeignKey(Album, on_delete=models.CASCADE, related_name="media")
    name = models.CharField(max_length=255)
    rel_path = models.CharField(max_length=500, unique=True)
    kind = models.CharField(max_length=1)
    size = models.BigIntegerField(default=0)
    mtime = models.FloatField(default=0)
    fingerprint = models.CharField(max_length=40, blank=True, db_index=True)
    taken_at = models.DateTimeField(null=True, blank=True)
    date_source = models.CharField(max_length=6, blank=True)  # exif, video, name, folder, file
    day = models.DateField(null=True, blank=True, db_index=True)  # jour local : filtres sans tables de fuseaux MariaDB
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    gps_source = models.CharField(max_length=6, blank=True)   # file | folder
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    duration = models.FloatField(null=True, blank=True)
    codec = models.CharField(max_length=16, blank=True)
    exif = models.JSONField(default=dict, blank=True)
    description = models.TextField(blank=True)
    search_text = models.TextField(blank=True)
    thumb_status = models.SmallIntegerField(default=0, db_index=True)  # 0 à faire, 1 ok, 2 échec
    web_status = models.SmallIntegerField(default=0, db_index=True)    # 0 inutile, 1 à convertir, 2 fait, 3 échec
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["taken_at", "id"]), models.Index(fields=["lat", "lon"]),
                   models.Index(fields=["album", "taken_at"])]


class Share(models.Model):
    token = models.CharField(max_length=64, unique=True, default=new_token)
    name = models.CharField(max_length=120)
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name="shares")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    allow_download = models.BooleanField(default=True)
    password_hash = models.CharField(max_length=200, blank=True)
    visits = models.PositiveIntegerField(default=0)
    revoked = models.BooleanField(default=False)
    media = models.ManyToManyField(Media, blank=True, related_name="shares")
    albums = models.ManyToManyField(Album, blank=True, related_name="shares")


class Job(models.Model):
    QUEUED, RUNNING, DONE, CANCELLING, CANCELLED, ERROR = "queued", "running", "done", "cancelling", "cancelled", "error"
    kind = models.CharField(max_length=10, default="scan")
    status = models.CharField(max_length=10, default=QUEUED, db_index=True)
    phase = models.CharField(max_length=12, blank=True)       # discover, index, cleanup
    params = models.JSONField(default=dict, blank=True)
    seen = models.PositiveIntegerField(default=0)             # fichiers vus pendant le parcours
    total = models.PositiveIntegerField(default=0)            # fichiers à indexer
    done = models.PositiveIntegerField(default=0)
    current = models.CharField(max_length=500, blank=True)
    stats = models.JSONField(default=dict, blank=True)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class Issue(models.Model):
    kind = models.CharField(max_length=12, db_index=True)     # exif, video, thumb, transcode, geocode, orphan, unknown
    path = models.CharField(max_length=500, blank=True)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Setting(models.Model):
    key = models.CharField(max_length=50, primary_key=True)
    value = models.JSONField(default=dict)
