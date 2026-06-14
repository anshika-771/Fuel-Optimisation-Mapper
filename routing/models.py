from django.contrib.gis.db import models as gis_models
from django.db import models


class FuelStation(models.Model):
    """A fuel station from the OPIS price list, geocoded to a point.

    `location` is a geography point (SRID 4326) so PostGIS distance/proximity
    operators return results in real-world meters and use a GiST spatial index.
    """

    opis_id = models.IntegerField(db_index=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=128)
    state = models.CharField(max_length=8)
    retail_price = models.DecimalField(max_digits=8, decimal_places=5, db_index=True)
    location = gis_models.PointField(geography=True, srid=4326, spatial_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["state", "city"]),
        ]

    def __str__(self):
        return f"{self.name} ({self.city}, {self.state}) @ ${self.retail_price}"
