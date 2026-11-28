import uuid

from django.db import models

from apps.accounts.models import User
from apps.wallets.models import Wallet


class Organization(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=160)
    slug = models.SlugField(unique=True)
    type = models.CharField(
        max_length=24,
        choices=[("SCHOLARSHIP_BOARD", "Scholarship board"), ("CORPORATE", "Corporate"), ("FAMILY", "Family")],
    )
    kyb_status = models.CharField(
        max_length=24,
        choices=[("DRAFT", "Draft"), ("SUBMITTED", "Submitted"), ("VERIFIED", "Verified"), ("REJECTED", "Rejected")],
        default="DRAFT",
    )
    kyb_reviewed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    kyb_note = models.TextField(blank=True)
    admin = models.ForeignKey(User, on_delete=models.PROTECT, related_name="organizations")
    treasury_wallet = models.ForeignKey(Wallet, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def verified_badge(self):
        return self.kyb_status == "VERIFIED"


class OrganizationKyb(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.OneToOneField(Organization, on_delete=models.CASCADE)
    registration_number = models.CharField(max_length=80, blank=True)
    tax_id = models.CharField(max_length=80, blank=True)
    signatory_name = models.CharField(max_length=160)
    signatory_email = models.EmailField()
    signatory_phone = models.CharField(max_length=32)
    document = models.FileField(upload_to="kyb/")
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class PortalConfig(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.OneToOneField(Organization, on_delete=models.CASCADE)
    required_fields = models.JSONField(default=list)
    award_letter_required = models.BooleanField(default=True)
    welcome_text = models.TextField(blank=True)
    is_accepting_applications = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
