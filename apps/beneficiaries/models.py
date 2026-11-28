import uuid

from django.db import models

from apps.accounts.models import User
from apps.organizations.models import Organization
from apps.wallets.models import Wallet


class BeneficiaryProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE)
    legal_name = models.CharField(max_length=160)
    matric_number = models.CharField(max_length=80, blank=True)
    institution = models.CharField(max_length=160, blank=True)
    course = models.CharField(max_length=160, blank=True)
    level = models.CharField(max_length=40, blank=True)
    national_id_last4 = models.CharField(max_length=4, blank=True)
    national_id_hash = models.CharField(max_length=64, blank=True)
    wallet = models.ForeignKey(Wallet, null=True, blank=True, on_delete=models.PROTECT)
    status = models.CharField(
        max_length=24,
        choices=[
            ("APPLIED", "Applied"),
            ("NEEDS_REUPLOAD", "Needs re-upload"),
            ("APPROVED", "Approved"),
            ("REJECTED", "Rejected"),
            ("SUSPENDED", "Suspended"),
        ],
        default="APPLIED",
    )
    reviewed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    review_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class EvidenceFile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(BeneficiaryProfile, on_delete=models.CASCADE)
    kind = models.CharField(max_length=24)
    file = models.FileField(upload_to="evidence/")
    content_type = models.CharField(max_length=100)
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    is_current = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class BankAccount(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(BeneficiaryProfile, on_delete=models.CASCADE)
    bank_code = models.CharField(max_length=10)
    bank_name = models.CharField(max_length=100)
    account_number = models.CharField(max_length=10)
    account_name = models.CharField(max_length=160)
    verified_at = models.DateTimeField(null=True, blank=True)
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
