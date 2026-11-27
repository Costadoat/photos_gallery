"""Service de fond : analyse des dossiers, miniatures, géocodage, conversion des vidéos."""
import logging
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from gallery import geocode, scanner, thumbs
from gallery.models import Issue, Job, Media, Place, Setting
from gallery.util import get_setting

log = logging.getLogger("gallery")


class Command(BaseCommand):
    help = "Worker de la galerie (à lancer en service systemd)"
    geo_pause = 0.0  # Nominatim injoignable : on patiente avant de réessayer (attribut de classe, car
    #                  les tests instancient la commande et appellent step() sans passer par handle())

    def handle(self, *a, **o):
        self.stop = False
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: setattr(self, "stop", True))
        Job.objects.filter(status=Job.CANCELLING).update(status=Job.CANCELLED, message="interrompu", finished_at=timezone.now())
        Job.objects.filter(status=Job.RUNNING).update(status=Job.QUEUED)  # reprise après coupure
        for sub in ("thumbs", "preview", "web", "public", "cache"):
            (Path(settings.DATA_DIR) / sub).mkdir(parents=True, exist_ok=True)
        self.last = {"phones": 0.0, "all": 0.0}
        self.pool = ThreadPoolExecutor(3)
        self.video_pool = ThreadPoolExecutor(1)
        self.video_job = None
        log.info("worker démarré")
        while not self.stop:
            close_old_connections()
            try:
                busy = self.step()
            except Exception:  # noqa
                log.exception("erreur dans le worker")
                busy = False
            if not busy:
                time.sleep(5)

    # Une itération : traite un seul type de tâche, dans l'ordre de priorité.
    def step(self):
        Setting.objects.update_or_create(key="worker_heartbeat", defaults={"value": time.time()})
        # Aucun scan ne tourne à cet instant (le worker est séquentiel) : une interruption demandée est donc terminée.
        Job.objects.filter(status=Job.CANCELLING).update(status=Job.CANCELLED, message="interrompu", finished_at=timezone.now())
        job = Job.objects.filter(status=Job.QUEUED).order_by("id").first()
        if job:
            scanner.run_scan(job)
            self.last["phones"] = self.last["all"] = time.time()
            return True
        self.schedule()
        return self.do_geocode() or self.do_thumbs() or self.do_transcode()

    def schedule(self):
        now = time.time()
        for scope, key in (("all", "scan_full_minutes"), ("phones", "scan_phones_minutes")):
            every = get_setting(key) * 60
            if every and now - self.last[scope] > every and not Job.objects.filter(status=Job.QUEUED).exists():
                Job.objects.create(params={"scope": scope, "auto": True})
                self.last[scope] = now
                return

    def do_geocode(self):
        if time.time() < self.geo_pause:
            return False
        place = Place.objects.filter(status=Place.PENDING, albums__isnull=False).first()
        if not place:
            return False
        try:
            geocode.resolve(place)
        except geocode.GeocodeError as exc:
            # Nominatim injoignable, en quota ou illisible : la question n'a pas été posée, donc le lieu
            # n'est pas « introuvable ». Il reste en attente et on laisse passer une minute.
            Issue.objects.get_or_create(kind="geocode", path=place.label, message=str(exc)[:300])
            self.geo_pause = time.time() + 60
        except Exception as exc:  # noqa — réponse inattendue : là, le lieu est bien en cause
            Issue.objects.create(kind="geocode", path=place.label, message=str(exc)[:300])
            place.status = Place.NOTFOUND
            place.save()
        return True

    def do_thumbs(self):
        rows = list(Media.objects.filter(thumb_status=0).order_by("-taken_at").values_list(
            "id", "rel_path", "kind", "duration")[:48])
        if not rows:
            return False
        base = Path(settings.PHOTOS_ROOT)
        res = list(self.pool.map(lambda r: (r[0], r[1], *thumbs.make_thumb(r[0], str(base / r[1]), r[2], r[3])), rows))
        for mid, rel, status, err in res:
            Media.objects.filter(id=mid).update(thumb_status=status)
            if status == 2:
                Issue.objects.create(kind="thumb", path=rel, message=err)
        return True

    def do_transcode(self):
        if self.video_job is not None:
            if not self.video_job[1].done():
                return False
            mid, fut, rel = self.video_job
            self.video_job = None
            try:
                fut.result()
                Media.objects.filter(id=mid).update(web_status=2)
            except Exception as exc:  # noqa
                Media.objects.filter(id=mid).update(web_status=3)
                Issue.objects.create(kind="transcode", path=rel, message=str(exc)[:300])
            return True
        m = Media.objects.filter(web_status=1).order_by("-taken_at").values_list("id", "rel_path").first()
        if not m:
            return False
        fut = self.video_pool.submit(thumbs.transcode, m[0], str(Path(settings.PHOTOS_ROOT) / m[1]))
        self.video_job = (m[0], fut, m[1])
        return False  # le worker continue pendant que ffmpeg travaille
