"""Load fuel stations into PostGIS.

Idempotent: if the committed geocoded cache exists it is loaded directly (no
network, no geocoding); otherwise it is built first, resolving coordinates
cheapest-source-first (Census Gazetteer -> Nominatim -> ORS). Run once after
migrate:

    python manage.py load_stations
"""
import csv
from pathlib import Path

from django.conf import settings
from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand
from django.db import transaction

from routing.models import FuelStation
from routing.services.station_geocoder import build_geocoded_cache

DATA_DIR = Path(settings.BASE_DIR) / "data"
SOURCE_CSV = DATA_DIR / "fuel-prices-for-be-assessment.csv"
GEOCODED_CACHE_CSV = DATA_DIR / "fuel-prices-geocoded.csv"
CITY_COORDS_CSV = DATA_DIR / "city_coords.csv"
GAZETTEER_CSV = DATA_DIR / "gazetteer_places.txt"


class Command(BaseCommand):
    help = "Geocode (once) and load fuel stations into the database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--rebuild-cache", action="store_true",
            help="Regenerate the geocoded cache even if it already exists.",
        )
        parser.add_argument(
            "--no-nominatim", action="store_true",
            help="Skip the free Nominatim tier when building the cache.",
        )
        parser.add_argument(
            "--no-ors", action="store_true",
            help="Skip the paid ORS geocoding tier when building the cache.",
        )

    def handle(self, *args, **options):
        if options["rebuild_cache"] or not GEOCODED_CACHE_CSV.exists():
            self.stdout.write("Building geocoded cache (free tiers first, ORS last)...")
            build_geocoded_cache(
                SOURCE_CSV,
                GEOCODED_CACHE_CSV,
                CITY_COORDS_CSV,
                GAZETTEER_CSV,
                ors_api_key=settings.ORS_API_KEY,
                ors_base_url=settings.ORS_BASE_URL,
                use_nominatim=not options["no_nominatim"],
                use_ors=not options["no_ors"],
                log=self.stdout.write,
            )

        stations = []
        with open(GEOCODED_CACHE_CSV, newline="") as handle:
            for row in csv.DictReader(handle):
                stations.append(FuelStation(
                    opis_id=int(row["opis_id"]),
                    name=row["name"],
                    address=row["address"],
                    city=row["city"],
                    state=row["state"],
                    retail_price=row["retail_price"],
                    location=Point(float(row["lng"]), float(row["lat"]), srid=4326),
                ))

        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(stations, batch_size=1000)

        self.stdout.write(self.style.SUCCESS(
            f"Loaded {len(stations)} fuel stations."
        ))
