from django.db import models


class City(models.Model):
    """US city centroid, used to geocode fuel stations and "City, ST" inputs offline."""

    name = models.CharField(max_length=128)
    name_key = models.CharField(max_length=128, db_index=True)  # normalised lookup key
    state = models.CharField(max_length=2, db_index=True)
    latitude = models.FloatField()
    longitude = models.FloatField()

    class Meta:
        unique_together = [("name_key", "state")]
        verbose_name_plural = "cities"

    def __str__(self):
        return f"{self.name}, {self.state}"


class FuelStation(models.Model):
    opis_id = models.IntegerField(db_index=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=128)
    state = models.CharField(max_length=2, db_index=True)
    rack_id = models.IntegerField(null=True, blank=True)
    retail_price = models.DecimalField(max_digits=8, decimal_places=4)
    # Coordinates come from the city centroid (the CSV has no coordinates).
    latitude = models.FloatField()
    longitude = models.FloatField()

    class Meta:
        indexes = [models.Index(fields=["latitude", "longitude"])]

    def __str__(self):
        return f"{self.name} ({self.city}, {self.state}) ${self.retail_price}"
