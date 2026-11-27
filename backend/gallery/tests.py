import datetime as dt
import io
import json
import os
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from unittest import mock

import piexif
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from PIL import Image

from . import geocode, scanner, thumbs, views_media
from .models import Album, Issue, Job, Media, Place, Share
from .util import MANUAL_GPS, parse_filename_datetime, parse_folder_name, parse_query

User = get_user_model()


def dms(v):
    v = abs(v); d = int(v); m = int((v - d) * 60); s = round(((v - d) * 60 - m) * 60 * 100)
    return ((d, 1), (m, 1), (s, 100))


def make_jpeg(path, when=None, gps=None, size=(640, 480), orientation=None, color=(200, 80, 40)):
    exif = {"0th": {}, "Exif": {}, "GPS": {}}
    if when:
        exif["Exif"][piexif.ExifIFD.DateTimeOriginal] = when.strftime("%Y:%m:%d %H:%M:%S").encode()
    if gps:
        exif["GPS"] = {piexif.GPSIFD.GPSLatitudeRef: b"N" if gps[0] >= 0 else b"S", piexif.GPSIFD.GPSLatitude: dms(gps[0]),
                       piexif.GPSIFD.GPSLongitudeRef: b"E" if gps[1] >= 0 else b"W", piexif.GPSIFD.GPSLongitude: dms(gps[1])}
    if orientation:
        exif["0th"][piexif.ImageIFD.Orientation] = orientation
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, "JPEG", exif=piexif.dump(exif))
    old = time.time() - 3600
    os.utime(path, (old, old))


def make_video(path, codec="libx264", location=None, created="2026-10-31T10:00:00Z"):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10", "-t", "1", "-pix_fmt", "yuv420p",
           "-c:v", codec, "-metadata", f"creation_time={created}"]
    if location:
        cmd += ["-metadata", f"location={location}"]
    subprocess.run(cmd + [str(path)], check=True)
    old = time.time() - 3600
    os.utime(path, (old, old))


class Base(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root, self.data = Path(self.tmp.name) / "photos", Path(self.tmp.name) / "data"
        self.root.mkdir(); self.data.mkdir()
        (self.root / scanner.MARKER).touch()
        self.ov = override_settings(PHOTOS_ROOT=self.root, DATA_DIR=self.data, USE_XACCEL=False,
                                    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
        self.ov.enable()
        self.admin = User.objects.create_user("renaud", password="motdepasse1", first_name="Renaud", is_superuser=True, is_staff=True)
        self.emma = User.objects.create_user("emma", password="motdepasse2", first_name="Emma")

    def tearDown(self):
        self.ov.disable(); self.tmp.cleanup()

    def scan(self, **p):
        j = Job.objects.create(params={"scope": "all", **p})
        scanner.run_scan(j)
        j.refresh_from_db()
        return j

    def login(self, user="renaud", pw="motdepasse1"):
        c = Client(); assert c.login(username=user, password=pw); return c


class Parsing(TestCase):
    def test_folder_names(self):
        p = parse_folder_name
        self.assertEqual(p("2026-10-31 Lisbonne"), (dt.date(2026, 10, 31), "d", None, "Lisbonne"))
        self.assertEqual(p("31-10-2026 Saint-Denis"), (dt.date(2026, 10, 31), "d", None, "Saint-Denis"))
        self.assertEqual((p("2024-05 Annecy, France").date, p("2024-05 Annecy, France").text),
                         (dt.date(2024, 5, 1), "Annecy, France"))
        self.assertEqual(p("Vacances 2019")[:2], (dt.date(2019, 1, 1), "y"))
        self.assertEqual(p("2024").text, "")
        self.assertEqual(p("Mr. Dupont v2.5"), (None, "", None, "Mr. Dupont v2.5"))

    def test_folder_date_ranges(self):
        """Séjours de plusieurs jours : la fin est retenue, et surtout elle ne pollue plus le lieu cherché."""
        p = parse_folder_name
        self.assertEqual(p("2026-11-15~18 Gourette"),
                         (dt.date(2026, 11, 15), "d", dt.date(2026, 11, 18), "Gourette"))
        self.assertEqual(p("2026-11-28~12-02 Pic Sanctus"),
                         (dt.date(2026, 11, 28), "d", dt.date(2026, 12, 2), "Pic Sanctus"))
        self.assertEqual(p("2026-12-28~2027-01-02 Japon"),
                         (dt.date(2026, 12, 28), "d", dt.date(2027, 1, 2), "Japon"))
        self.assertEqual(p("2026-11-15 ~ 18 Gourette").date_end, dt.date(2026, 11, 18))   # espaces tolérés
        self.assertEqual(p("2026-11-28~02 Col du Galibier").date_end, dt.date(2026, 12, 2))  # change de mois
        self.assertEqual(p("2026-12-28~01-02 Japon").date_end, dt.date(2027, 1, 2))          # change d'année
        self.assertEqual(p("2024-02-28~29 Annecy").date_end, dt.date(2024, 2, 29))           # année bissextile
        self.assertIsNone(p("2023-02-28~29 Annecy").date_end)                                # 29 février inexistant
        self.assertEqual(p("2026-11-15~99 Lieu"), (dt.date(2026, 11, 15), "d", None, "Lieu"))  # fin illisible
        self.assertEqual(p("2026_07_14~20 Gourette rando").text, "Gourette rando")

    def test_folder_month_and_year_ranges(self):
        """Plages au niveau du mois (« 2024-03~04 Bolivie ») et de l'année : la fin est le dernier jour."""
        p = parse_folder_name
        self.assertEqual(p("2024-03~04 Bolivie"), (dt.date(2024, 3, 1), "m", dt.date(2024, 4, 30), "Bolivie"))
        self.assertEqual(p("2026-12~2027-01 Réveillon"),
                         (dt.date(2026, 12, 1), "m", dt.date(2027, 1, 31), "Réveillon"))
        self.assertEqual(p("2024-12~01 Hiver").date_end, dt.date(2025, 1, 31))       # change d'année
        self.assertEqual(p("2024-01~02 Bissextile").date_end, dt.date(2024, 2, 29))  # février à 29 jours
        self.assertEqual(p("2023-01~02 Normale").date_end, dt.date(2023, 2, 28))
        self.assertEqual(p("2018~2019 Travaux"), (dt.date(2018, 1, 1), "y", dt.date(2019, 12, 31), "Travaux"))

    def test_folder_ranges_written_with_a_dash(self):
        """Plages écrites avec un tiret au lieu du tilde : « 2008-02-11-12 Paris » va du 11 au 12."""
        p = parse_folder_name
        self.assertEqual(p("2008-02-11-12 Paris"), (dt.date(2008, 2, 11), "d", dt.date(2008, 2, 12), "Paris"))
        self.assertEqual(p("2024-08-17-24 Chambord").date_end, dt.date(2024, 8, 24))
        self.assertEqual(p("2019-2020 Basile"), (dt.date(2019, 1, 1), "y", dt.date(2020, 12, 31), "Basile"))
        # un nom qui commence par un nombre n'est pas une date : il doit rester entier
        self.assertEqual(p("1997-07-23 3 seigneurs").text, "3 seigneurs")
        self.assertEqual(p("2017-07-03 3 jours Gourette").text, "3 jours Gourette")
        self.assertEqual(p("1998 80 ans papi").text, "80 ans papi")
        # un séparateur suivi d'un mot qui commence par un chiffre n'ouvre pas une plage
        self.assertEqual(p("2005-11-25_1er_soir").text, "1er soir")
        self.assertEqual(p("2005-11-29_2eme_soir").text, "2eme soir")
        self.assertEqual(p("2008-07-16_Castillo_Mayor").text, "Castillo Mayor")

    def test_folder_range_separators(self):
        """L'esperluette et les mots « au » et « à » ouvrent aussi une plage, collés ou non."""
        p = parse_folder_name
        self.assertEqual(p("2005-12-11&12 Gourette"), (dt.date(2005, 12, 11), "d", dt.date(2005, 12, 12), "Gourette"))
        self.assertEqual(p("2015-06-09 à 14 Audierne"), (dt.date(2015, 6, 9), "d", dt.date(2015, 6, 14), "Audierne"))
        self.assertEqual(p("1997-04-05 au 12 Logroño"), (dt.date(1997, 4, 5), "d", dt.date(1997, 4, 12), "Logroño"))
        self.assertEqual(p("2007-06-18au22 Traversée des Landes").date_end, dt.date(2007, 6, 22))
        # « au » et « à » restent des mots quand ils ne sont pas suivis d'un nombre seul
        self.assertEqual(p("1990-05-29 au bord de l'eau").text, "au bord de l'eau")
        self.assertIsNone(p("2017-08-10 à 15h Pouy").date_end)

    def test_exif_date_inside_a_stay(self):
        """Une photo prise au milieu d'un séjour n'est plus mesurée par rapport au seul premier jour."""
        from .scanner import _gap_days
        start, end = dt.date(2026, 11, 15), dt.date(2026, 11, 18)
        self.assertEqual(_gap_days(dt.date(2026, 11, 17), start, end), 0)
        self.assertEqual(_gap_days(dt.date(2026, 11, 20), start, end), 2)
        self.assertEqual(_gap_days(dt.date(2026, 11, 13), start, end), 2)

    def test_query(self):
        q = parse_query("Lisbonne juillet 2023")
        self.assertEqual((q["words"], q["from"], q["to"]), (["lisbonne"], dt.date(2023, 7, 1), dt.date(2023, 8, 1)))
        q = parse_query("12/05/2024 plage")
        self.assertEqual((q["words"], q["from"], q["to"]), (["plage"], dt.date(2024, 5, 12), dt.date(2024, 5, 13)))
        self.assertEqual(parse_query("décembre")["month"], 12)
        self.assertEqual(parse_query("2022")["from"], dt.date(2022, 1, 1))
        self.assertEqual(parse_query("chat noir")["words"], ["chat", "noir"])

    def test_filename_dates(self):
        self.assertEqual(parse_filename_datetime("PXL_20241031_142355123.mp4").hour, 14)
        self.assertIsNone(parse_filename_datetime("photo.jpg"))


class ScanTests(Base):
    def populate(self):
        a = self.root / "albums" / "2026-10-31 Lisbonne"
        make_jpeg(a / "gps.jpg", dt.datetime(2026, 10, 31, 15, 0, 0), gps=(-33.8688, -151.2093))
        make_jpeg(a / "plain.jpg", dt.datetime(2026, 10, 31, 16, 0, 0))
        make_jpeg(a / "wrongclock.jpg", dt.datetime(2010, 1, 1, 0, 0, 0))     # horloge fausse -> date du dossier
        make_jpeg(a / "rot.jpg", orientation=6, size=(800, 400))
        Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(a / "t.png"); os.utime(a / "t.png", (time.time() - 3600,) * 2)
        (a / "photo.RAF").write_bytes(b"raw"); (a / ".syncthing.x.tmp").write_bytes(b"t")
        (a / "Mr. Dupont").mkdir(); make_jpeg(a / "Mr. Dupont" / "i.v2.jpg", dt.datetime(2026, 10, 31, 9, 0, 0))
        make_video(a / "v.mp4", location="+38.7223-009.1393/")
        p = self.root / "telephones" / "emma"
        make_jpeg(p / "Camera" / "IMG_20241031_142355.jpg", None, gps=(48.8584, 2.2945))
        make_jpeg(p / "Camera" / "PXL_20230704_101500.jpg", None)
        for f in (p / "Camera").iterdir(): os.utime(f, (time.time() - 3600,) * 2)

    def test_full_scan(self):
        self.populate()
        j = self.scan()
        self.assertEqual(j.status, Job.DONE, j.message)
        self.assertEqual(Media.objects.count(), 9)
        self.assertFalse(Media.objects.filter(name__endswith=".RAF").exists())
        g = Media.objects.get(name="gps.jpg")
        self.assertAlmostEqual(g.lat, -33.8688, 3); self.assertAlmostEqual(g.lon, -151.2093, 3)   # signes S / W respectés
        self.assertEqual((g.gps_source, g.date_source, g.day), ("file", "exif", dt.date(2026, 10, 31)))
        self.assertEqual(Media.objects.get(name="wrongclock.jpg").day, dt.date(2026, 10, 31))
        self.assertEqual(Media.objects.get(name="wrongclock.jpg").date_source, "folder")
        rot = Media.objects.get(name="rot.jpg"); self.assertEqual((rot.width, rot.height), (400, 800))
        v = Media.objects.get(name="v.mp4")
        self.assertEqual((v.kind, v.codec, v.date_source), ("V", "h264", "video"))
        self.assertAlmostEqual(v.lat, 38.7223, 3); self.assertAlmostEqual(v.lon, -9.1393, 3)
        self.assertEqual(Media.objects.get(name="PXL_20230704_101500.jpg").date_source, "name")
        self.assertEqual(Media.objects.get(name="PXL_20230704_101500.jpg").album.kind, "phone")
        self.assertEqual(Media.objects.get(name="IMG_20241031_142355.jpg").album.owner, self.emma)
        self.assertEqual(Media.objects.get(name="i.v2.jpg").album.rel_path, "albums/2026-10-31 Lisbonne/Mr. Dupont")
        alb = Album.objects.get(rel_path="albums/2026-10-31 Lisbonne")
        self.assertEqual((alb.date, alb.place_query, alb.place.status), (dt.date(2026, 10, 31), "Lisbonne", "pending"))
        self.assertEqual(Album.objects.get(name="Mr. Dupont").place, alb.place)                    # hérite du lieu
        self.assertEqual(j.stats["expected"], 10)                                                    # comptage rapide : 9 médias + le RAF (le fichier .syncthing caché n'est pas compté)
        # idempotent
        self.assertEqual(self.scan().stats["new"], 0)
        # suppression d'un fichier
        (self.root / "albums" / "2026-10-31 Lisbonne" / "plain.jpg").unlink()
        self.assertEqual(self.scan().stats["removed"], 1)

    def test_place_applies_to_media(self):
        self.populate(); self.scan()
        place = Place.objects.get(label="Lisbonne")
        with mock.patch.object(geocode, "search", return_value=[{"display_name": "Lisbonne, Portugal", "lat": 38.72, "lon": -9.14, "importance": 0.8, "type": "city"}]):
            geocode.resolve(place)
        place.refresh_from_db(); self.assertEqual(place.status, "ok")
        p = Media.objects.get(name="plain.jpg")
        self.assertEqual((p.gps_source, round(p.lat, 2)), ("folder", 38.72))
        self.assertAlmostEqual(Media.objects.get(name="gps.jpg").lat, -33.8688, 3)               # le vrai GPS reste prioritaire
        self.assertIn("portugal", Media.objects.get(name="plain.jpg").search_text)

    def test_ambiguous_decision(self):
        c = [{"importance": 0.62, "display_name": "Saint-Denis, Seine-Saint-Denis"}, {"importance": 0.6, "display_name": "Saint-Denis, La Réunion"}]
        self.assertEqual(geocode.decide(c)[0], "ambiguous")
        self.assertEqual(geocode.decide([])[0], "notfound")

    def test_recent_files_skipped_and_mass_delete_guard(self):
        a = self.root / "albums" / "2026-01-01 Test"
        make_jpeg(a / "new.jpg", dt.datetime(2026, 1, 1, 12, 0, 0)); os.utime(a / "new.jpg", None)
        self.assertEqual(self.scan().stats["recent"], 1)
        self.assertEqual(Media.objects.count(), 0)
        for i in range(60): make_jpeg(a / f"p{i}.jpg", dt.datetime(2026, 1, 1, 12, 0, i % 60))
        os.utime(a / "new.jpg", (time.time() - 3600,) * 2)
        self.scan(); self.assertEqual(Media.objects.count(), 61)
        for f in a.glob("p*.jpg"): f.unlink()
        j = self.scan(); self.assertEqual(Media.objects.count(), 61); self.assertIn("par sécurité", j.message)
        self.scan(allow_mass_delete=True); self.assertEqual(Media.objects.count(), 1)

    def test_missing_marker_refuses_scan(self):
        (self.root / scanner.MARKER).unlink()
        self.assertEqual(self.scan().status, Job.ERROR)

    def test_derived_files(self):
        self.populate(); self.scan()
        m = Media.objects.get(name="rot.jpg")
        self.assertEqual(thumbs.make_thumb(m.id, str(self.root / m.rel_path), "P")[0], 1)
        self.assertEqual(Image.open(thumbs.thumb_path(m.id)).size, (240, 480))                    # orientation appliquée
        v = Media.objects.get(name="v.mp4")
        self.assertEqual(thumbs.make_thumb(v.id, str(self.root / v.rel_path), "V", v.duration)[0], 1)
        self.assertEqual(Media.objects.filter(web_status=1).count(), 0)                            # H.264 : pas de conversion
        make_video(self.root / "albums" / "2026-10-31 Lisbonne" / "old.mp4", codec="mpeg4")
        self.scan()
        o = Media.objects.get(name="old.mp4"); self.assertEqual(o.web_status, 1)
        thumbs.transcode(o.id, str(self.root / o.rel_path))
        self.assertTrue(thumbs.web_path(o.id).stat().st_size > 0)
        info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(thumbs.web_path(o.id))], capture_output=True, text=True).stdout)
        self.assertEqual(info["streams"][0]["codec_name"], "h264")


class ApiTests(Base):
    def setUp(self):
        super().setUp()
        a = self.root / "albums" / "2026-10-31 Lisbonne"
        make_jpeg(a / "a.jpg", dt.datetime(2026, 10, 31, 15, 0, 0), gps=(38.7223, -9.1393))
        make_jpeg(a / "b.jpg", dt.datetime(2026, 10, 31, 16, 0, 0), gps=(38.7224, -9.1394))
        make_jpeg(self.root / "albums" / "2023-07-14 Annecy" / "c.jpg", dt.datetime(2023, 7, 14, 10, 0, 0), gps=(45.9, 6.12))
        make_video(a / "clip.mp4", location="+38.7000-009.1000/")
        self.scan()
        self.c = self.login()

    def test_search_and_filters(self):
        def names(**q): return sorted(i["name"] for i in self.c.get("/api/media", q).json()["items"])
        self.assertEqual(names(q="annecy"), ["c.jpg"])
        self.assertEqual(names(q="ANNECY juillet 2023"), ["c.jpg"])
        self.assertEqual(names(q="lisboa"), [])
        self.assertEqual(names(q="lisbonne", type="video"), ["clip.mp4"])
        self.assertEqual(names(date_from="2023-07-14", date_to="2023-07-14"), ["c.jpg"])
        self.assertEqual(self.c.get("/api/media", {"q": "2023"}).json()["count"], 1)
        r = self.c.get("/api/timeline").json()["months"]
        self.assertEqual([(m["y"], m["m"], m["n"]) for m in r], [(2026, 10, 3), (2023, 7, 1)])

    def test_description_is_searchable(self):
        m = Media.objects.get(name="a.jpg")
        self.c.generic("PATCH", f"/api/media/{m.id}", json.dumps({"description": "Coucher de soleil sur le Tage"}), "application/json")
        self.assertEqual([i["name"] for i in self.c.get("/api/media", {"q": "tage"}).json()["items"]], ["a.jpg"])

    def test_map_clusters(self):
        far = self.c.get("/api/map/clusters", {"zoom": 3, "bbox": "-180,-90,180,90", "init": 1}).json()
        self.assertEqual(far["total"], 4); self.assertEqual(sum(c["n"] for c in far["clusters"]), 4)
        self.assertLessEqual(len(far["clusters"]), 2)
        near = self.c.get("/api/map/clusters", {"zoom": 18, "bbox": "-10,38,-9,39"}).json()["clusters"]
        self.assertEqual(sorted(c["n"] for c in near), [1, 1, 1])
        lst = self.c.get("/api/media", {"bbox": "-10,38.7,-9,38.8"}).json()["items"]
        self.assertEqual(len(lst), 3)

    def test_restricted_album(self):
        alb = Album.objects.get(name="2023-07-14 Annecy"); m = Media.objects.get(name="c.jpg")
        r = self.c.post(f"/api/albums/{alb.id}/update", json.dumps({"restricted": True, "allowed_users": [self.admin.id]}), "application/json")
        self.assertEqual(r.status_code, 200)
        e = self.login("emma", "motdepasse2")
        self.assertEqual(e.get("/api/media", {"q": "annecy"}).json()["items"], [])
        self.assertEqual(e.get(f"/f/thumb/{m.id}").status_code, 404)
        self.assertEqual(e.get(f"/api/media/{m.id}").status_code, 404)
        self.assertEqual(e.get(f"/f/original/{m.id}").status_code, 404)
        self.assertEqual(self.c.get(f"/f/thumb/{m.id}").status_code, 200)
        self.assertEqual(e.post(f"/api/albums/{alb.id}/update", json.dumps({"restricted": False}), "application/json").status_code, 404)
        alb.refresh_from_db(); self.assertTrue(alb.restricted)                                     # Emma ne voit même pas ce dossier
        self.assertEqual(Client().get(f"/f/thumb/{m.id}").status_code, 401)                       # anonyme

    def test_files_and_range(self):
        v = Media.objects.get(name="clip.mp4")
        r = self.c.get(f"/f/video/{v.id}", HTTP_RANGE="bytes=0-99")
        self.assertEqual((r.status_code, r["Content-Range"].startswith("bytes 0-99/")), (206, True))
        self.assertEqual(self.c.get(f"/f/preview/{Media.objects.get(name='a.jpg').id}").status_code, 200)

    def test_share_lifecycle(self):
        ids = list(Media.objects.filter(name__in=["a.jpg", "clip.mp4"]).values_list("id", flat=True))
        r = self.c.post("/api/shares", json.dumps({"name": "Lisbonne", "media_ids": ids, "days": 7}), "application/json").json()
        tok, g = r["token"], Client()
        self.assertEqual(r["count"], 2); self.assertTrue(r["allow_download"])
        info = g.get(f"/api/s/{tok}").json(); self.assertFalse(info["locked"])
        items = g.get(f"/api/s/{tok}/items").json()["items"]
        self.assertEqual(len(items), 2); self.assertTrue(all("lat" not in i for i in items))        # jamais de GPS
        a = Media.objects.get(name="a.jpg"); c = Media.objects.get(name="c.jpg")
        self.assertEqual(g.get(f"/f/s/{tok}/thumb/{a.id}").status_code, 200)
        self.assertEqual(g.get(f"/f/s/{tok}/thumb/{c.id}").status_code, 404)                       # hors partage
        # copie téléchargée sans GPS, original intact
        dl = g.get(f"/f/s/{tok}/download/{a.id}")
        data = b"".join(dl.streaming_content)
        self.assertNotIn(b"GPS", subprocess.run(["exiftool", "-a", "-G1", "-"], input=data, capture_output=True).stdout)
        self.assertIn(b"GPS", subprocess.run(["exiftool", "-a", "-G1", str(self.root / a.rel_path)], capture_output=True).stdout)
        z = zipfile.ZipFile(io.BytesIO(b"".join(g.get(f"/f/s/{tok}/zip").streaming_content)))
        self.assertEqual(sorted(z.namelist()), ["a.jpg", "clip.mp4"]); self.assertIsNone(z.testzip())
        zb = z.read("a.jpg"); self.assertNotIn(b"GPS", subprocess.run(["exiftool", "-a", "-G1", "-"], input=zb, capture_output=True).stdout)
        ffo = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-"], input=z.read("clip.mp4"), capture_output=True).stdout
        self.assertNotIn(b"location", ffo.lower())
        # désactiver le téléchargement
        self.c.generic("PATCH", f"/api/shares/{r['id']}", json.dumps({"allow_download": False}), "application/json")
        self.assertEqual(g.get(f"/f/s/{tok}/download/{a.id}").status_code, 403)
        self.assertEqual(g.get(f"/f/s/{tok}/zip").status_code, 403)
        # expiration vérifiée côté serveur à chaque requête
        Share.objects.filter(pk=r["id"]).update(expires_at=timezone.now() - dt.timedelta(seconds=1))
        for url in (f"/api/s/{tok}", f"/api/s/{tok}/items", f"/f/s/{tok}/thumb/{a.id}", f"/f/s/{tok}/zip"):
            self.assertEqual(g.get(url).status_code, 410, url)
        # prolonger la réactive
        self.c.generic("PATCH", f"/api/shares/{r['id']}", json.dumps({"extend_days": 7}), "application/json")
        self.assertEqual(g.get(f"/f/s/{tok}/thumb/{a.id}").status_code, 200)
        self.c.generic("PATCH", f"/api/shares/{r['id']}", json.dumps({"revoked": True}), "application/json")
        self.assertEqual(g.get(f"/f/s/{tok}/thumb/{a.id}").status_code, 410)
        self.assertEqual(g.get("/api/s/inconnu").status_code, 404)

    def test_share_tokens_unique_and_password(self):
        ids = [Media.objects.first().id]
        t = {self.c.post("/api/shares", json.dumps({"media_ids": ids}), "application/json").json()["token"] for _ in range(3)}
        self.assertEqual(len(t), 3)                                                                  # bug de l'ancien site : jeton identique
        r = self.c.post("/api/shares", json.dumps({"media_ids": ids, "password": "secret12"}), "application/json").json()
        g = Client()
        self.assertTrue(g.get(f"/api/s/{r['token']}").json()["locked"])
        self.assertEqual(g.get(f"/api/s/{r['token']}/items").status_code, 403)
        self.assertEqual(g.post(f"/api/s/{r['token']}/unlock", json.dumps({"password": "faux"}), "application/json").status_code, 403)
        self.assertEqual(g.post(f"/api/s/{r['token']}/unlock", json.dumps({"password": "secret12"}), "application/json").status_code, 200)
        self.assertEqual(g.get(f"/api/s/{r['token']}/items").status_code, 200)

    def test_preview_only_for_large_photos(self):
        d = self.root / "albums" / "2026-12-01 Test"
        make_jpeg(d / "big.jpg", dt.datetime(2026, 12, 1, 10, 0, 0), size=(3600, 2400), gps=(1.0, 1.0))
        make_jpeg(d / "small.jpg", dt.datetime(2026, 12, 1, 11, 0, 0), size=(1200, 800), gps=(1.0, 1.0))
        self.scan()
        big, small = Media.objects.get(name="big.jpg"), Media.objects.get(name="small.jpg")
        r = self.c.get(f"/f/preview/{big.id}"); body = b"".join(r.streaming_content)
        self.assertEqual(Image.open(io.BytesIO(body)).size, (1920, 1280)); self.assertTrue(thumbs.preview_path(big.id).exists())
        r = self.c.get(f"/f/preview/{small.id}"); body = b"".join(r.streaming_content)
        self.assertEqual(body, (self.root / small.rel_path).read_bytes()); self.assertFalse(thumbs.preview_path(small.id).exists())
        sh = self.c.post("/api/shares", json.dumps({"media_ids": [small.id]}), "application/json").json()
        guest = b"".join(Client().get(f"/f/s/{sh['token']}/preview/{small.id}").streaming_content)
        self.assertNotIn(b"GPS", subprocess.run(["exiftool", "-a", "-G1", "-"], input=guest, capture_output=True).stdout)  # invité : sans GPS

    def test_cancel_and_worker_status(self):
        from .models import Setting
        j = Job.objects.create(params={"scope": "all"})
        self.assertFalse(self.c.get("/api/admin/status").json()["worker_alive"])                  # aucun worker n'a donné signe de vie
        self.c.post(f"/api/admin/jobs/{j.id}/cancel", "{}", "application/json")
        j.refresh_from_db(); self.assertEqual(j.status, Job.CANCELLED)                           # plus de « Interruption… » éternelle
        r = Job.objects.create(status=Job.RUNNING); self.c.post(f"/api/admin/jobs/{r.id}/cancel", "{}", "application/json")
        r.refresh_from_db(); self.assertEqual(r.status, Job.CANCELLING)
        from .management.commands.run_worker import Command
        cmd = Command(); cmd.last = {"phones": time.time(), "all": time.time()}; cmd.step()      # le worker finalise et signale sa présence
        r.refresh_from_db(); self.assertEqual(r.status, Job.CANCELLED)
        self.assertTrue(self.c.get("/api/admin/status").json()["worker_alive"])

    def test_single_progress_bar(self):
        from .views_admin import percent
        mk = lambda **k: Job(status="running", **k)
        self.assertEqual(percent(mk(phase="count")), 0)
        self.assertEqual(percent(mk(phase="discover", seen=50, stats={"expected": 100})), 5)
        self.assertEqual(percent(mk(phase="index", done=0, total=200)), 10)
        self.assertEqual(percent(mk(phase="index", done=100, total=200)), 53.5)
        self.assertEqual(percent(mk(phase="index", done=0, total=0)), 97)
        self.assertEqual(percent(Job(status="done")), 100)
        seq = [percent(mk(phase="discover", seen=i, stats={"expected": 100})) for i in range(0, 101, 10)] + [percent(mk(phase="index", done=i, total=100)) for i in range(0, 101, 10)]
        self.assertEqual(seq, sorted(seq))                                                           # la barre ne recule jamais

    def test_geocode_bbox(self):
        fake = io.BytesIO(json.dumps([{"display_name": "Annecy", "lat": "45.9", "lon": "6.12", "importance": .6, "boundingbox": ["45.8", "46.0", "6.0", "6.2"]}]).encode())
        with mock.patch("urllib.request.urlopen", return_value=fake):
            r = geocode.search("Annecy")
        self.assertEqual(r[0]["bbox"], [[45.8, 6.0], [46.0, 6.2]])

    def test_geocode_errors_are_explained(self):
        import urllib.error
        cases = [(urllib.error.HTTPError("u", 403, "Forbidden", {}, None), "403"),
                 (urllib.error.HTTPError("u", 429, "Too Many", {}, None), "minute"),
                 (urllib.error.URLError("Name or service not known"), "Name or service not known")]
        for exc, expected in cases:
            with mock.patch("urllib.request.urlopen", side_effect=exc):
                r = self.c.get("/api/geocode", {"q": "Lisbonne"})
            self.assertEqual(r.status_code, 502); self.assertIn(expected, r.json()["error"])

    def test_folder_without_location(self):
        """Cas « costa » : le dossier conteneur est non localisé, ses sous-dossiers gardent leur propre lieu."""
        a = self.root / "albums" / "2026-10-31 Lisbonne"
        make_jpeg(a / "nogps.jpg", dt.datetime(2026, 10, 31, 17, 0, 0))
        make_jpeg(a / "Repas" / "x.jpg", dt.datetime(2026, 10, 31, 18, 0, 0))                     # classement : hérite
        make_jpeg(a / "2026-11-01 Belém" / "y.jpg", dt.datetime(2026, 11, 1, 9, 0, 0))             # daté : son propre lieu
        self.scan()
        place = Place.objects.get(label="Lisbonne"); place.lat, place.lon, place.status = 38.7, -9.1, "ok"; place.save(); geocode.apply_place(place)
        alb, rep, bel = (Album.objects.get(name=n) for n in ("2026-10-31 Lisbonne", "Repas", "2026-11-01 Belém"))
        self.assertEqual(rep.place, place); self.assertEqual(bel.place.label, "Belém")
        self.assertEqual(round(Media.objects.get(name="x.jpg").lat, 1), 38.7)
        post = lambda body: self.c.post(f"/api/albums/{alb.id}/update", json.dumps(body), "application/json")
        self.assertEqual(post({"no_place": True, "apply_children": True}).status_code, 200)
        alb.refresh_from_db(); rep.refresh_from_db(); bel.refresh_from_db()
        self.assertTrue(alb.no_place); self.assertIsNone(alb.place)
        self.assertFalse(rep.no_place); self.assertFalse(bel.no_place)                                  # ne concerne pas les sous-dossiers
        self.assertIsNone(rep.place); self.assertIsNone(Media.objects.get(name="x.jpg").lat)           # classement : plus rien à hériter
        self.assertEqual(bel.place.label, "Belém")                                                      # le dossier daté garde son lieu
        self.assertIsNone(Media.objects.get(name="nogps.jpg").lat)
        self.assertAlmostEqual(Media.objects.get(name="a.jpg").lat, 38.7223, 3)                         # le vrai GPS d'une photo reste
        self.assertTrue(self.c.get(f"/api/albums/{alb.id}").json()["album"]["no_place"])
        self.assertNotIn("Lisbonne", [p["label"] for p in self.c.get("/api/places").json()["places"]])  # plus « à localiser »
        self.c.post(f"/api/albums/{bel.id}/update", json.dumps({"no_place": True}), "application/json")  # un sous-dossier seul
        bel.refresh_from_db(); self.assertTrue(bel.no_place); self.assertIsNone(bel.place)
        self.assertEqual(post({"no_place": False}).status_code, 200)                                     # retour en arrière
        self.assertEqual(round(Media.objects.get(name="nogps.jpg").lat, 1), 38.7)
        e = self.login("emma", "motdepasse2")                                                          # réservé à l'administrateur
        e.post(f"/api/albums/{alb.id}/update", json.dumps({"no_place": True}), "application/json")
        alb.refresh_from_db(); self.assertFalse(alb.no_place)

    def test_only_the_admin_chooses_places(self):
        """Écran des lieux, décision, recherche sur la carte : réservés à l'administrateur. Un autre compte
        peut créer un dossier, mais les coordonnées qu'il enverrait sont ignorées."""
        lieu = Place.objects.create(key="porto", label="Porto", status=Place.OK, lat=41.15, lon=-8.61,
                                    display_name="Porto, Portugal", manual=True)
        e = self.login("emma", "motdepasse2")
        self.assertEqual(e.get("/api/places").status_code, 403)
        self.assertEqual(e.post(f"/api/places/{lieu.id}", json.dumps({"lat": 0, "lon": 0}), "application/json").status_code, 403)
        self.assertEqual(e.get("/api/geocode", {"q": "Porto"}).status_code, 403)
        r = e.post("/api/albums", json.dumps({"date": "2026-11-03", "place": {"label": "Porto", "lat": 0, "lon": 0,
                                                                             "display_name": "Ailleurs"}}), "application/json")
        self.assertEqual(r.json()["name"], "2026-11-03 Porto")       # le dossier est créé, avec son nom
        lieu.refresh_from_db()
        self.assertEqual((lieu.lat, lieu.lon, lieu.display_name), (41.15, -8.61, "Porto, Portugal"))   # rien d'écrasé
        self.assertEqual(self.c.get("/api/places").status_code, 200)  # l'administrateur, lui, y a accès

    def test_container_folders_are_not_places(self):
        """Arborescence réelle : « Costa/A Nous!/Ecole/1990-05-29 Biscarosse » — seul le dossier daté est cherché."""
        base = self.root / "albums" / "Costa" / "A Nous!" / "Ecole"
        make_jpeg(base / "1990-05-29 Biscarosse" / "a.jpg", dt.datetime(1990, 5, 29, 10, 0, 0))
        make_jpeg(base / "Bilbao" / "b.jpg", dt.datetime(2000, 1, 1, 10, 0, 0))
        make_jpeg(base / "1989-06-03 Hinx" / "Plans" / "c.jpg", dt.datetime(1989, 6, 3, 10, 0, 0))
        self.scan()
        self.assertEqual(sorted(Place.objects.exclude(label="Lisbonne").exclude(label="Annecy").values_list("label", flat=True)), ["Biscarosse", "Hinx"])
        for n in ("Costa", "A Nous!", "Ecole", "Bilbao"):
            al = Album.objects.get(name=n); self.assertEqual((al.place_query, al.place), ("", None))
        self.assertEqual(Album.objects.get(name="Plans").place.label, "Hinx")                           # hérite du dossier daté parent

    def test_manual_place_in_properties(self):
        make_jpeg(self.root / "albums" / "Vrac" / "v.jpg", dt.datetime(2020, 1, 1, 10, 0, 0)); self.scan()
        al = Album.objects.get(name="Vrac"); self.assertIsNone(al.place)
        post = lambda q: self.c.post(f"/api/albums/{al.id}/update", json.dumps({"place_query": q}), "application/json")
        post("Bilbao"); al.refresh_from_db()
        self.assertEqual((al.place.label, al.place_manual), ("Bilbao", True))                            # saisie explicite : toujours cherchée
        post(""); al.refresh_from_db()
        self.assertEqual((al.place, al.place_query, al.place_manual), (None, "", False))                 # champ vidé : règle automatique

    def test_recompute_places_command(self):
        from django.core.management import call_command
        a = self.root / "albums" / "2026-10-31 Lisbonne"
        make_jpeg(a / "nogps.jpg", dt.datetime(2026, 10, 31, 17, 0, 0)); make_jpeg(a / "Repas" / "x.jpg", dt.datetime(2026, 10, 31, 18, 0, 0))
        make_jpeg(a / "2026-11-01 Belém" / "y.jpg", dt.datetime(2026, 11, 1, 9, 0, 0)); self.scan()
        place = Place.objects.get(label="Lisbonne"); place.lat, place.lon, place.status = 38.7, -9.1, "ok"; place.save(); geocode.apply_place(place)
        # état hérité de l'ancienne règle : tout « non localisé », un dossier de classement avec un lieu propre erroné
        Album.objects.filter(rel_path__startswith="albums/2026-10-31 Lisbonne").update(no_place=True, place=None)
        Album.objects.filter(name="Repas").update(place_query="Repas", place=Place.objects.create(key="repas", label="Repas"))
        Media.objects.filter(album__no_place=True, gps_source="folder").update(lat=None, lon=None, gps_source="")
        out = io.StringIO(); call_command("recompute_places", "--unflag-all", "--dry-run", stdout=out)
        self.assertEqual(Album.objects.filter(no_place=True).count(), 3); self.assertIn("3 marqués", out.getvalue())   # simulation : rien ne change
        call_command("recompute_places", "--unflag-all", stdout=io.StringIO())
        self.assertEqual(Album.objects.filter(no_place=True).count(), 0)
        rep, bel = Album.objects.get(name="Repas"), Album.objects.get(name="2026-11-01 Belém")
        self.assertEqual((rep.place, rep.place_query), (place, ""))                                      # classement : hérite du parent
        self.assertEqual(bel.place.label, "Belém")                                                      # daté : son propre lieu
        self.assertEqual(round(Media.objects.get(name="nogps.jpg").lat, 1), 38.7)
        self.assertEqual(round(Media.objects.get(name="x.jpg").lat, 1), 38.7)
        self.assertIsNone(Media.objects.get(name="y.jpg").lat)                                           # Belém : en attente du géocodage

    def test_album_cover_auto_and_manual(self):
        d = self.root / "albums" / "2025-05-05 Test"
        for i in range(5): make_jpeg(d / f"p{i}.jpg", dt.datetime(2025, 5, 5, 8 + i, 0, 0))
        make_video(d / "early.mp4", created="2025-05-05T05:00:00Z")                                        # vidéo la plus ancienne
        self.scan()
        cover = lambda name: next(a for a in self.c.get("/api/albums/root").json()["children"] if a["name"] == name)
        mid = lambda n: Media.objects.get(name=n).id
        self.assertEqual(cover("2025-05-05 Test")["cover"], mid("p2.jpg"))                                  # photo du milieu, pas la vidéo ni la 1re
        self.assertEqual(cover("2026-10-31 Lisbonne")["cover"], mid("b.jpg"))                                # 2 photos + 1 vidéo : photo du milieu
        alb = Album.objects.get(name="2025-05-05 Test")
        post = lambda body, aid=None: self.c.post(f"/api/albums/{aid or alb.id}/cover", json.dumps(body), "application/json")
        self.assertEqual(post({"media_id": mid("p4.jpg")}).status_code, 200)
        self.assertEqual((cover("2025-05-05 Test")["cover"], cover("2025-05-05 Test")["cover_manual"]), (mid("p4.jpg"), True))
        self.assertEqual(post({"media_id": mid("a.jpg")}).status_code, 400)                                 # photo d'un autre dossier
        self.assertEqual(post({"media_id": None}).status_code, 200)                                          # retour à l'automatique
        self.assertEqual((cover("2025-05-05 Test")["cover"], cover("2025-05-05 Test")["cover_manual"]), (mid("p2.jpg"), False))
        post({"media_id": mid("p4.jpg")}); (d / "p4.jpg").unlink(); self.scan()                             # photo supprimée : retombe sur l'auto
        c = cover("2025-05-05 Test"); self.assertEqual(c["cover_manual"], False); self.assertTrue(c["cover"])
        Album.objects.filter(pk=alb.pk).update(restricted=True)                                              # dossier restreint : invisible pour Emma
        self.assertEqual(self.login("emma", "motdepasse2").post(f"/api/albums/{alb.id}/cover", json.dumps({"media_id": None}), "application/json").status_code, 404)
        self.assertEqual(Client().post(f"/api/albums/{alb.id}/cover", "{}", "application/json").status_code, 401)

    def test_hide_whatsapp_filter(self):
        d = self.root / "albums" / "2024-10-31 Mix"
        for n in ("IMG-20241031-WA0012.jpg", "Hawaii.jpg", "Wales_2020.jpg", "img-20241031-wa0001.jpg"):
            make_jpeg(d / n, dt.datetime(2024, 10, 31, 12, 0, 0), gps=(10.0, 10.0))
        make_video(d / "VID-20241031-WA0003.mp4", location="+10.0000+010.0000/"); self.scan()
        names = lambda **q: sorted(i["name"] for i in self.c.get("/api/media", {"q": "2024-10-31", **q}).json()["items"])
        self.assertEqual(len(names()), 5)                                                                   # sans filtre : tout
        self.assertEqual(names(hide_wa="1"), ["Hawaii.jpg", "Wales_2020.jpg"])                              # « wa » dans un mot : conservé
        months = lambda **q: sum(m["n"] for m in self.c.get("/api/timeline", {"q": "2024-10-31", **q}).json()["months"])
        self.assertEqual((months(), months(hide_wa="1")), (5, 2))
        near = lambda **q: sum(c["n"] for c in self.c.get("/api/map/clusters", {"zoom": 18, "bbox": "9,9,11,11", **q}).json()["clusters"])
        self.assertEqual((near(), near(hide_wa="1")), (5, 2))                                               # la vidéo WA a aussi un GPS

    def test_share_content_listing_and_removal(self):
        ids = list(Media.objects.filter(name__in=["a.jpg", "b.jpg"]).values_list("id", flat=True))
        r = self.c.post("/api/shares", json.dumps({"media_ids": ids}), "application/json").json()
        self.assertEqual(len(self.c.get("/api/media", {"share": r["id"]}).json()["items"]), 2)
        self.assertEqual(self.login("emma", "motdepasse2").get("/api/media", {"share": r["id"]}).status_code, 404)   # pas le lien d'Emma
        self.c.generic("DELETE", f"/api/shares/{r['id']}/media", json.dumps({"media_ids": ids[:1]}), "application/json")
        self.assertEqual(len(self.c.get("/api/media", {"share": r["id"]}).json()["items"]), 1)

    def test_album_share_and_zip(self):
        alb = Album.objects.get(name="2026-10-31 Lisbonne")
        r = self.c.post("/api/shares", json.dumps({"album_ids": [alb.id]}), "application/json").json()
        self.assertEqual(r["count"], 3)
        z = zipfile.ZipFile(io.BytesIO(b"".join(self.c.get(f"/api/albums/{alb.id}/zip").streaming_content)))
        self.assertEqual(sorted(z.namelist()), ["2026-10-31 Lisbonne/a.jpg", "2026-10-31 Lisbonne/b.jpg", "2026-10-31 Lisbonne/clip.mp4"])

    def test_upload_resume_and_dedup(self):
        buf = io.BytesIO(); Image.new("RGB", (300, 200), (10, 120, 200)).save(buf, "JPEG"); data = buf.getvalue()
        c = self.login(); r = c.post("/api/albums", json.dumps({"date": "2026-11-02", "place": {"label": "Porto", "lat": 41.15, "lon": -8.61, "display_name": "Porto, Portugal"}}), "application/json").json()
        aid, h = r["id"], {"HTTP_X_FILE_NAME": "porto%20%C3%A9t%C3%A9.jpg", "HTTP_X_TOTAL_SIZE": str(len(data))}
        self.assertEqual(r["name"], "2026-11-02 Porto")
        half = len(data) // 2
        r1 = c.post(f"/api/albums/{aid}/upload", data[:half], "application/octet-stream", HTTP_X_OFFSET="0", **h).json()
        self.assertEqual(r1["offset"], half)
        self.assertEqual(c.get(f"/api/albums/{aid}/upload", {"name": "porto été.jpg", "size": len(data)}).json()["offset"], half)  # reprise
        self.assertEqual(c.post(f"/api/albums/{aid}/upload", data[half:], "application/octet-stream", HTTP_X_OFFSET="5", **h).status_code, 409)
        r2 = c.post(f"/api/albums/{aid}/upload", data[half:], "application/octet-stream", HTTP_X_OFFSET=str(half), **h).json()
        self.assertTrue(r2["done"]); m = Media.objects.get(pk=r2["id"])
        self.assertEqual((m.name, m.gps_source, round(m.lat, 2)), ("porto été.jpg", "folder", 41.15))
        self.assertEqual(m.day, dt.date(2026, 11, 2) if m.date_source == "folder" else m.day)
        r3 = c.post(f"/api/albums/{aid}/upload", data, "application/octet-stream", HTTP_X_OFFSET="0", **{**h, "HTTP_X_FILE_NAME": "copie.jpg"}).json()
        self.assertTrue(r3.get("duplicate"))
        bad = c.post(f"/api/albums/{aid}/upload", b"x", "application/octet-stream", HTTP_X_OFFSET="0", HTTP_X_FILE_NAME="DSCF0001.RAF", HTTP_X_TOTAL_SIZE="1")
        self.assertEqual(bad.status_code, 415)

    def test_auth_and_admin_rules(self):
        self.assertEqual(Client().get("/api/media").status_code, 401)
        e = self.login("emma", "motdepasse2")
        for url in ("/api/admin/issues", "/api/admin/users", "/api/admin/settings"):
            self.assertEqual(e.get(url).status_code, 403, url)
        self.assertEqual(e.post("/api/admin/scan", "{}", "application/json").status_code, 403)
        bad = Client()
        for _ in range(10): bad.post("/api/auth/login", json.dumps({"username": "emma", "password": "x"}), "application/json")
        self.assertEqual(bad.post("/api/auth/login", json.dumps({"username": "emma", "password": "motdepasse2"}), "application/json").status_code, 429)
        st = self.c.get("/api/admin/status").json(); self.assertEqual(st["counts"]["media"], 4)

    def test_place_review_flow(self):
        p = Place.objects.get(label="Lisbonne"); p.status = "ambiguous"; p.candidates = [{"display_name": "Lisbonne, Portugal", "lat": 38.72, "lon": -9.13}]; p.save()
        self.assertIn("Lisbonne", [x["label"] for x in self.c.get("/api/places").json()["places"]])
        self.assertEqual(self.c.post(f"/api/places/{p.id}", json.dumps({"candidate": 0}), "application/json").status_code, 200)
        p.refresh_from_db(); self.assertEqual((p.status, p.manual), ("ok", True))
        self.assertTrue((self.root / ".gallery" / "places.json").exists())
        Place.objects.all().delete(); scanner.load_places_file()                                     # les corrections survivent à un rescan complet
        self.assertEqual(Place.objects.get(label="Lisbonne").lat, 38.72)

    def test_password_reset_mail(self):
        from django.core import mail
        self.emma.email = "emma@example.org"; self.emma.save()
        Client().post("/api/auth/reset", json.dumps({"identifier": "emma"}), "application/json")
        self.assertEqual(len(mail.outbox), 1)
        import re
        uid, tok = re.search(r"/reinit/([^/]+)/(\S+)", mail.outbox[0].body).groups()
        r = Client().post("/api/auth/reset/confirm", json.dumps({"uid": uid, "token": tok, "password": "nouveaumdp9"}), "application/json")
        self.assertEqual(r.status_code, 200); self.assertTrue(User.objects.get(username="emma").check_password("nouveaumdp9"))


def _cand(name, lat, lon, importance=0.0, **kw):
    noms = kw.get("names") or [name]
    return {"name": noms[0], "names": noms, "display_name": kw.get("display", name), "lat": lat, "lon": lon,
            "importance": importance, "class": kw.get("cls", "place"), "type": kw.get("type", ""),
            "addresstype": kw.get("at", ""), "rank": 16, "cc": kw.get("cc", "fr"), "bbox": None}


class Decision(TestCase):
    """La règle qui décide si un lieu est placé automatiquement ou envoyé dans « Lieux à confirmer »."""

    def test_same_place_listed_several_times(self):
        """Nominatim renvoie « Paris » plusieurs fois — la commune, le département, l'arrondissement — avec
        des importances voisines. Ce n'est pas une ambiguïté : c'est le même endroit."""
        r = [_cand("Paris", 48.857, 2.341, .96), _cand("Paris", 48.86, 2.35, .86), _cand("Paris", 33.66, -95.56, .55)]
        statut, best = geocode.decide(r, "Paris")
        self.assertEqual((statut, round(best["lat"], 2)), (Place.OK, 48.86))

    def test_summit_without_wikipedia_page(self):
        """Un sommet sans article a une importance proche de zéro : l'ancien seuil de 0,4 l'écartait."""
        r = [_cand("Pic Sanctus", 42.86, -0.36, .02, type="peak")]
        self.assertEqual(geocode.decide(r, "Pic Sanctus")[0], Place.OK)

    def test_place_buried_in_a_longer_folder_name(self):
        """« Ski Gourette », « Vacances Ile de Ré » : le lieu est noyé dans le nom du dossier."""
        r = [_cand("Gourette", 42.95, -0.33, .35), _cand("Gourmette", 47.0, 3.0, .20)]
        self.assertEqual(geocode.decide(r, "Ski Gourette")[1]["name"], "Gourette")
        r = [_cand("Île de Ré", 46.19, -1.37, .55)]
        self.assertEqual(geocode.decide(r, "Vacances Ile de Ré")[0], Place.OK)

    def test_abbreviated_saint(self):
        """« St » vaut « Saint » pour la comparaison des noms, sans quoi « St Lary » ne trouverait rien."""
        r = [_cand("Saint-Jean-de-Luz", 43.39, -1.66, .55), _cand("Luz-Saint-Sauveur", 42.87, -0.00, .40)]
        statut, best = geocode.decide(r, "St Jean de Luz")
        self.assertEqual((statut, best["name"]), (Place.OK, "Saint-Jean-de-Luz"))

    def test_localised_names(self):
        """Avec accept-language=fr, Nominatim renvoie « Valence » pour Valencia. Sans les variantes de nom,
        un dossier « valencia » ne correspondait plus qu'à Valencia County, au Nouveau-Mexique."""
        esp = _cand("Valence", 39.47, -0.37, .78, names=["Valence", "Valencia", "València"],
                    display="Valence, Espagne")
        usa = _cand("Valencia County", 34.65, -106.8, .55, display="Valencia County, Nouveau-Mexique")
        statut, best = geocode.decide([usa, esp], "valencia")
        self.assertEqual((statut, best["display_name"]), (Place.OK, "Valence, Espagne"))

    def test_name_variants_are_extracted(self):
        """L'ordre dépend de la priorité des clés ; seul le contenu importe ici."""
        d = {"display_name": "Valence, Espagne", "name": "Valence",
             "namedetails": {"name": "Valence", "name:es": "Valencia", "ref": "V", "alt_name": "València"}}
        self.assertCountEqual(geocode._names(d), ["Valence", "Valencia", "València"])
        self.assertEqual(geocode._names(d)[0], "Valence")   # le nom principal reste en tête

    def test_result_order_is_not_trusted(self):
        """Rien ne garantit que Nominatim renvoie le plus connu en premier : c'est l'importance qui tranche."""
        petit = _cand("Murcia", 10.60, 123.04, .40, display="Murcia, Philippines")
        grand = _cand("Murcie", 37.98, -1.13, .72, names=["Murcie", "Murcia"], display="Murcie, Espagne")
        self.assertEqual(geocode.decide([petit, grand], "murcia")[1]["display_name"], "Murcie, Espagne")

    def test_country_with_many_translations(self):
        """Un pays porte des dizaines de traductions, classées alphabétiquement. Plafonner sans trier
        reléguait « name:fr » au-delà de la limite : « Japon » disparaissait des variantes du Japon,
        dont le premier nom est en japonais."""
        nd = {"name": "\u65e5\u672c", "name:fr": "Japon"}
        nd.update({f"name:{c}": f"Japon-{c}" for c in ("ab", "af", "am", "ar", "az", "be", "bg", "bn",
                                                       "br", "bs", "ca", "cs", "cy", "da")})
        noms = geocode._names({"display_name": "Japon", "name": "\u65e5\u672c", "namedetails": nd})
        self.assertIn("Japon", noms)

    def test_display_name_head_counts_as_a_name(self):
        """Le début du display_name est le nom dans la langue demandée : il sert de secours."""
        japon = {"names": ["\u65e5\u672c", "Nippon"], "name": "\u65e5\u672c", "display_name": "Japon",
                 "lat": 36.5, "lon": 137.9, "importance": .938}
        self.assertEqual(geocode.decide([japon], "Japon")[0], Place.OK)

    def test_a_single_wrong_candidate_is_refused(self):
        """« Pic du Néouvielle » se faisait placer sur « Pic Lumière, Rue du Néouvielle », une piste de ski,
        parce qu'un candidat unique était accepté sans vérification."""
        r = [_cand("Pic Lumière", 42.8, 0.1, 0.0, display="Pic Lumière, Rue du Néouvielle, Saint-Lary")]
        self.assertEqual(geocode.decide(r, "Pic du Néouvielle"), (Place.AMBIGUOUS, None))

    def test_connecting_words_are_ignored(self):
        """« Aquarium Biarritz » doit retrouver « Aquarium de Biarritz » : les mots de liaison varient
        d'une écriture à l'autre. Et les mots porteurs n'ont pas besoin de se suivre."""
        self.assertEqual(geocode.decide([_cand("Aquarium de Biarritz", 43.48, -1.57, .25)],
                                        "Aquarium Biarritz")[0], Place.OK)
        self.assertEqual(geocode.decide([_cand("Pic de Néouvielle", 42.84, 0.12, .15)],
                                        "Pic du Néouvielle")[0], Place.OK)
        self.assertEqual(geocode.decide([_cand("Réserve naturelle nationale du Néouvielle", 42.85, .14, .2)],
                                        "Réserve du Néouvielle")[0], Place.OK)

    def test_a_lone_candidate_must_still_carry_the_name(self):
        """Nominatim propose toujours quelque chose. « Pic Adam » à La Réunion n'est pas une réponse à
        « Pic Sanctus », même en étant le seul candidat : le vrai sommet n'est pas dans OpenStreetMap."""
        r = [_cand("Pic Adam", -20.9, 55.5, .245, type="peak", display="Pic Adam, La Réunion")]
        self.assertEqual(geocode.decide(r, "Pic Sanctus"), (Place.AMBIGUOUS, None))

    def test_generic_words_are_not_evidence(self):
        """« Petite mer » attrapait « Petite mer d'Aral » sur deux mots qui ne désignent rien."""
        resto = _cand("Petite Mer", 53.5, 12.7, 0.0, names=["Petite Mer", "Kleines Meer"])
        aral = _cand("North Aral Sea", 46.3, 60.8, .433, names=["North Aral Sea", "Petite mer d'Aral"],
                     display="Petite mer d'Aral, Kazakhstan")
        self.assertEqual(geocode.decide([resto, aral], "Petite mer"), (Place.AMBIGUOUS, None))
        # mais un mot générique suivi d'un vrai nom reste une preuve
        self.assertEqual(geocode.decide([_cand("Lac d'Artouste", 42.88, -0.40, .25)], "Lac d'Artouste")[0],
                         Place.OK)

    def test_legacy_candidates_match_on_display_name(self):
        """Candidats d'avant l'enrichissement : faute de variantes, le nom est déduit du display_name."""
        vieux = {"display_name": "Lisbonne, Portugal", "lat": 38.72, "lon": -9.14, "importance": .8}
        self.assertEqual(geocode.decide([vieux], "Lisbonne")[0], Place.OK)

    def test_names_in_another_language_or_another_order(self):
        """Appris des données réelles : le bon candidat porte souvent les mêmes mots dans un autre ordre,
        dispersés parmi d'autres, et avec le mot générique traduit — « pico », « tuc », « hourquette »."""
        cas = [
            ("Pic de Peyrelue", [_cand("Pico de Peyrelue o Peiralun", 42.84, -0.37, .16),
                                 _cand("Geougue de Peyrelue", 42.85, -0.38, .10)]),
            ("Mont Agut de Betpouey", [_cand("Hourquette du Mont Agut", 42.87, 0.14, .107),
                                       _cand("Passage du Mont Agut", 42.88, 0.15, .10)]),
            ("Zumaia Deba", [_cand("Deba eta Zumaia arteko marearteko zabalgunea", 43.29, -2.3, .257),
                             _cand("Deba kalea", 43.3, -2.35, .05)]),
        ]
        for libelle, candidats in cas:
            with self.subTest(libelle=libelle):
                self.assertEqual(geocode.decide(candidats, libelle)[0], Place.OK)

    def test_roads_shops_and_agencies_are_ignored(self):
        """Un album ne parle jamais d'une agence immobilière, mais Nominatim en propose faute de mieux."""
        r = [_cand("Agence des Lacs", 44.0, -0.9, 0.0, cls="office")]
        self.assertEqual(geocode.decide(r, "Lacs d'Arjuzanx"), (Place.AMBIGUOUS, None))

    def test_common_nouns_prove_nothing(self):
        """« Pompe piscine » ne doit pas atterrir sur la piscine de Mirebeau-sur-Bèze, en Côte-d'Or."""
        self.assertEqual(geocode.decide([_cand("Piscine de Mirebeau-sur-Bèze", 47.4, 5.3, 0.0)],
                                        "Pompe piscine"), (Place.AMBIGUOUS, None))
        self.assertEqual(geocode.decide([_cand("Maison du Lac", 48.4, -3.9, 0.0)],
                                        "Maison lac"), (Place.AMBIGUOUS, None))

    def test_no_name_match_is_never_guessed(self):
        """Si aucun candidat ne porte le nom cherché, on ne devine pas : l'utilisateur tranchera."""
        r = [_cand("Aspique", 44.0, 1.0, .10), _cand("Autre chose", 40.0, 3.0, .10)]
        self.assertEqual(geocode.decide(r, "Réunion de rentrée"), (Place.AMBIGUOUS, None))

    def test_true_homonyms_need_a_clear_favourite(self):
        """Deux Saint-Denis également connus restent ambigus : rien ne permet de choisir."""
        r = [_cand("Saint-Denis", 48.93, 2.35, .62), _cand("Saint-Denis", -20.88, 55.45, .60)]
        self.assertEqual(geocode.decide(r, "Saint-Denis"), (Place.AMBIGUOUS, None))

    def test_empty_and_single_results(self):
        self.assertEqual(geocode.decide([]), (Place.NOTFOUND, None))
        self.assertEqual(geocode.decide([_cand("Lisbonne", 38.72, -9.14, .8)], "Lisbonne")[0], Place.OK)

    def test_country_is_placed_on_its_capital(self):
        """Le centre géométrique d'un pays tombe en plein désert pour l'Égypte : on prend la capitale,
        le nom affiché restant celui du pays. Le point est mémorisé dans le candidat."""
        pays = _cand("Égypte", 26.2, 29.2, .80, at="country", cc="eg", display="Égypte")
        pays["capital"] = [30.04, 31.23]
        self.assertEqual(geocode._point(pays, query_ok=False), (30.04, 31.23))
        ville = _cand("Le Caire", 30.04, 31.23, .70)
        self.assertEqual(geocode._point(ville, query_ok=False), (30.04, 31.23))

    def test_stale_candidates_are_recognised(self):
        self.assertFalse(geocode.stale(Place(label="x", candidates=[{"names": ["X"]}])))
        self.assertTrue(geocode.stale(Place(label="x", candidates=[{"name": "X"}])))
        self.assertTrue(geocode.stale(Place(label="x", candidates=[])))

    def test_redecide_protects_manual_and_stale_places(self):
        """Un lieu validé à la main n'est jamais remis en cause, et des candidats d'avant l'enrichissement
        ne doivent pas faire basculer un lieu correct en ambigu."""
        manuel = Place.objects.create(key="audierne", label="Audierne", status=Place.OK, manual=True,
                                      lat=48.02, lon=-4.53, candidates=[])
        self.assertFalse(geocode.redecide(manuel))
        perime = Place.objects.create(key="gourette", label="Gourette", status=Place.OK, lat=42.95, lon=-0.33,
                                      candidates=[{"display_name": "Gourette", "lat": 42.95, "lon": -0.33,
                                                   "importance": .35}])
        self.assertFalse(geocode.redecide(perime))
        perime.refresh_from_db()
        self.assertEqual(perime.status, Place.OK)

class CorrectionTools(TestCase):
    """Les outils de correction : choisir un candidat pour un dossier, placer une photo à la main,
    et les propositions venues du dossier parent et des sous-dossiers."""

    def setUp(self):
        # Dossier photos temporaire : sans lui, placer une photo à la main écrirait
        # .gallery/media-gps.json dans le VRAI dossier photos (GALLERY_PHOTOS_ROOT).
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root, data = Path(tmp.name) / "photos", Path(tmp.name) / "data"
        root.mkdir(); data.mkdir()
        ov = override_settings(PHOTOS_ROOT=root, DATA_DIR=data)
        ov.enable()
        self.addCleanup(ov.disable)
        self.u = User.objects.create_superuser("renaud", "r@x.fr", "mdp-de-test-1234")
        self.c = Client()
        self.c.force_login(self.u)
        self.parent = Album.objects.create(rel_path="albums/Promenades", name="Promenades", kind="album")
        self.album = Album.objects.create(rel_path="albums/Promenades/2024-07-01 Ursuya", name="2024-07-01 Ursuya",
                                          kind="album", parent=self.parent, place_query="Ursuya")
        self.media = Media.objects.create(album=self.album, rel_path="albums/Promenades/2024-07-01 Ursuya/a.jpg",
                                          name="a.jpg", kind="P")

    def test_choosing_a_candidate_places_the_album(self):
        """Le candidat retenu dans les propriétés est enregistré tel quel, sans repasser par le worker."""
        r = self.c.post(f"/api/albums/{self.album.id}/update", content_type="application/json", data=json.dumps(
            {"place": {"label": "Urtsua", "lat": 43.31, "lon": -1.33, "display_name": "Urtsua, Macaye"}}))
        self.assertEqual(r.status_code, 200)
        self.album.refresh_from_db()
        self.assertTrue(self.album.place_manual)
        self.assertEqual(self.album.place_query, "Urtsua")
        self.assertEqual((self.album.place.status, self.album.place.manual), (Place.OK, True))
        self.media.refresh_from_db()
        self.assertEqual((round(self.media.lat, 2), self.media.gps_source), (43.31, "folder"))

    def test_bad_coordinates_are_refused(self):
        r = self.c.post(f"/api/albums/{self.album.id}/update", content_type="application/json", data=json.dumps(
            {"place": {"label": "Nulle part", "lat": 200, "lon": 0}}))
        self.assertEqual(r.status_code, 400)

    def test_a_photo_can_be_placed_by_hand(self):
        r = self.c.patch(f"/api/media/{self.media.id}", content_type="application/json",
                         data=json.dumps({"lat": 43.3, "lon": -1.3}))
        self.assertEqual(r.status_code, 200)
        self.media.refresh_from_db()
        self.assertEqual((round(self.media.lat, 1), self.media.gps_source), (43.3, MANUAL_GPS))

    def test_a_hand_placed_photo_survives_reindexing(self):
        """Une retouche du fichier ne doit pas rendre la photo à la position de son dossier."""
        self.media.lat, self.media.lon, self.media.gps_source = 43.3, -1.3, MANUAL_GPS
        self.media.save()
        e = {"album": self.album, "name": "a.jpg", "mtime": 0, "existing": self.media,
             "kind": "P", "fp": "", "size": 1}
        meta = {"taken": None, "lat": None, "lon": None, "w": None, "h": None, "exif": {},
                "codec": "", "duration": None}
        champs = scanner.fields_for(e, meta)
        self.assertEqual((champs["lat"], champs["gps_source"]), (43.3, MANUAL_GPS))

    def test_clearing_a_photo_position_returns_to_the_folder(self):
        place = Place.objects.create(key="urtsua", label="Urtsua", status=Place.OK, lat=43.31, lon=-1.33)
        self.album.place = place
        self.album.save()
        self.media.lat, self.media.lon, self.media.gps_source = 0.0, 0.0, MANUAL_GPS
        self.media.save()
        self.c.patch(f"/api/media/{self.media.id}", content_type="application/json",
                     data=json.dumps({"lat": None}))
        self.media.refresh_from_db()
        self.assertEqual((round(self.media.lat, 2), self.media.gps_source), (43.31, "folder"))

    def test_review_screen_suggests_the_parent_and_the_children(self):
        """Un lieu introuvable doit proposer le lieu du dossier parent et ceux des sous-dossiers."""
        attendu = Place.objects.create(key="ursuya", label="Ursuya", status=Place.NOTFOUND)
        self.album.place = attendu
        self.album.save()
        voisin = Place.objects.create(key="macaye", label="Macaye", status=Place.OK, lat=43.3, lon=-1.33,
                                      display_name="Macaye, Pyrénées-Atlantiques")
        self.parent.place = voisin
        self.parent.save()
        enfant_lieu = Place.objects.create(key="col de pinodieta", label="Col de Pinodiéta", status=Place.OK,
                                           lat=43.32, lon=-1.40, display_name="Col de Pinodiéta")
        Album.objects.create(rel_path=self.album.rel_path + "/montee", name="montee", kind="album",
                             parent=self.album, place=enfant_lieu)
        r = self.c.get("/api/places")
        ligne = next(p for p in r.json()["places"] if p["id"] == attendu.id)
        sources = {s["label"]: s["source"] for s in ligne["suggestions"]}
        self.assertEqual(sources, {"Macaye": "dossier parent", "Col de Pinodiéta": "sous-dossier"})
    def test_album_stats_are_cached(self):
        """Le compteur et la couverture sont rangés en base par l'analyse, et relus tels quels."""
        scanner.refresh_album_stats()
        self.album.refresh_from_db()
        self.parent.refresh_from_db()
        self.assertEqual(self.album.media_count, 1)
        self.assertEqual(self.parent.media_count, 1)          # le compte remonte au dossier parent
        self.assertEqual(self.album.cover_auto_id, self.media.id)
        d = views_media.album_json(self.album, self.u)
        self.assertEqual((d["count"], d["cover"]), (1, self.media.id))

    def test_a_restricted_subfolder_falls_back_to_a_live_count(self):
        """Le compte en base ignore les droits : dès qu'un sous-dossier est caché pour celui qui regarde,
        on recalcule. Sans cela le visiteur verrait un compteur trop généreux."""
        prive = Album.objects.create(rel_path=self.parent.rel_path + "/prive", name="prive", kind="album",
                                     parent=self.parent, restricted=True)
        Media.objects.create(album=prive, rel_path=prive.rel_path + "/secret.jpg", name="secret.jpg", kind="P")
        scanner.refresh_album_stats()
        self.parent.refresh_from_db()
        self.assertEqual(self.parent.media_count, 2)
        invite = User.objects.create_user("invite", "i@x.fr", "mdp-de-test-1234")
        caches = views_media.hidden_paths(invite)
        self.assertIn(prive.rel_path, caches)
        self.assertEqual(views_media.album_json(self.parent, invite, hidden=caches)["count"], 1)
        self.assertEqual(views_media.album_json(self.parent, self.u, hidden=())["count"], 2)
    def test_folder_search_finds_a_folder_by_name(self):
        r = self.c.get("/api/albums/search?q=ursuya")
        self.assertIn("2024-07-01 Ursuya", [a["name"] for a in r.json()["albums"]])

    def test_folder_search_ignores_accents_and_case(self):
        a = Album.objects.create(rel_path="albums/Promenades/2024-08-02 Néouvielle", kind="album",
                                 name="2024-08-02 Néouvielle", parent=self.parent)
        r = self.c.get("/api/albums/search?q=NEOUVIELLE")
        self.assertIn(a.id, [x["id"] for x in r.json()["albums"]])

    def test_folder_search_does_not_return_the_subfolders(self):
        """Chercher « Promenades » ne doit pas remonter tout ce qu'il contient."""
        r = self.c.get("/api/albums/search?q=promenades")
        self.assertEqual([a["name"] for a in r.json()["albums"]], ["Promenades"])

    def test_photos_are_found_by_a_parent_folder_name(self):
        """Une photo rangée dans « Ursuya / Repas » doit se trouver en cherchant « Ursuya »."""
        sous = Album.objects.create(rel_path=self.album.rel_path + "/Repas", name="Repas", kind="album",
                                    parent=self.album)
        m = Media.objects.create(album=sous, rel_path=sous.rel_path + "/b.jpg", name="b.jpg", kind="P")
        scanner.refresh_album_stats()
        r = self.c.get("/api/media?q=ursuya")
        self.assertIn(m.id, [x["id"] for x in r.json()["items"]])
    def test_do_not_localise_from_the_review_screen(self):
        """« Ne pas localiser » vaut pour tous les dossiers qui cherchaient ce même texte, et les photos
        perdent la position héritée du dossier — celles qui ont leur propre GPS la gardent."""
        lieu = Place.objects.create(key="anniversaire sylvain", label="Anniversaire Sylvain",
                                    status=Place.NOTFOUND)
        autre = Album.objects.create(rel_path="albums/Promenades/2019-05-05 Anniversaire Sylvain", kind="album",
                                     name="2019-05-05 Anniversaire Sylvain", parent=self.parent, place=lieu)
        self.album.place = lieu
        self.album.save()
        self.media.lat, self.media.lon, self.media.gps_source = 1.0, 1.0, "folder"
        self.media.save()
        propre = Media.objects.create(album=autre, rel_path=autre.rel_path + "/c.jpg", name="c.jpg", kind="P",
                                      lat=2.0, lon=2.0, gps_source="file")
        r = self.c.post(f"/api/places/{lieu.id}", content_type="application/json",
                        data=json.dumps({"no_place": True}))
        self.assertEqual((r.status_code, r.json()["albums"]), (200, 2))
        for a in (self.album, autre):
            a.refresh_from_db()
            self.assertTrue(a.no_place)
            self.assertIsNone(a.place_id)
        self.media.refresh_from_db()
        self.assertEqual((self.media.lat, self.media.gps_source), (None, ""))
        propre.refresh_from_db()
        self.assertEqual((propre.lat, propre.gps_source), (2.0, "file"))
        self.assertFalse(Place.objects.filter(pk=lieu.id).exists())   # plus aucun dossier ne s'y rattache

    def test_review_screen_gives_the_folder_paths(self):
        lieu = Place.objects.create(key="ursuya", label="Ursuya", status=Place.NOTFOUND)
        self.album.place = lieu
        self.album.save()
        ligne = next(x for x in self.c.get("/api/places").json()["places"] if x["id"] == lieu.id)
        self.assertEqual(ligne["albums"], [{"id": self.album.id, "name": self.album.name,
                                            "path": self.album.rel_path}])
        self.assertEqual(ligne["albums_total"], 1)
