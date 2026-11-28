
import uuid

from django.conf import settings
from django.db import models


class NotificationLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    channel = models.CharField(max_length=16)
    destination = models.CharField(max_length=160, blank=True)
    subject = models.CharField(max_length=160)
    body = models.TextField()
    status = models.CharField(max_length=24, default="SENT")
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class KeeperHeartbeat(models.Model):
    name = models.CharField(max_length=48, primary_key=True)
    last_seen_at = models.DateTimeField()
    details = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)
