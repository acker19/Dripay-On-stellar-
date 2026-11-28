# Create your models here.
from django.db import models


class DemoSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    fx_rate_override = models.DecimalField(max_digits=18, decimal_places=7, null=True, blank=True)
    kyb_auto_approve_override = models.BooleanField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(id=1)[0]
