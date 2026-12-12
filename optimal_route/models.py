from django.db import models


class FuelStation(models.Model):
    opis_id = models.PositiveIntegerField(primary_key=True)

    name = models.CharField(max_length=100)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    rack_id = models.PositiveIntegerField()

    # Money as Decimal, not float. The CSV has up to 8 decimals
    # (e.g. 3.00733333), so we store them exactly as given.
    price = models.DecimalField(max_digits=10, decimal_places=8)

    # Nullable: cities we fail to match get no coordinates
    # and are skipped at query time.
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['lat', 'lng'])]

    def __str__(self):
        return f'{self.name} ({self.city}, {self.state}) ${self.price}'