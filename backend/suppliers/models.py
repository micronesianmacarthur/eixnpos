from django.db import models
from django.db.models.functions import Lower


class Supplier(models.Model):
    name = models.CharField(max_length=200)
    contact_name = models.CharField(max_length=200, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=50, blank=True)
    address = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # Supplier names are the human identifier used when receiving stock;
            # two suppliers differing only by case ("Acme" / "acme") are the same
            # supplier to the person picking one from the dropdown. The
            # serializer gives the friendly 400; this index closes the race
            # between two concurrent creates.
            models.UniqueConstraint(
                Lower('name'), name='uniq_supplier_name_ci',
            ),
        ]

    def __str__(self):
        return self.name
