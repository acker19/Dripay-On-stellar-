import uuid

from django.db import models

from apps.beneficiaries.models import BankAccount, BeneficiaryProfile


class Payout(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(BeneficiaryProfile, on_delete=models.CASCADE)
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT)
    amount_ngn = models.DecimalField(max_digits=18, decimal_places=2)
    status = models.CharField(max_length=24, default="PENDING")
    idempotency_key = models.CharField(max_length=160, unique=True)
    provider_reference = models.CharField(max_length=80, blank=True)
    session_id = models.CharField(max_length=80, blank=True)
    failure_reason = models.TextField(blank=True)
    submission_attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    receipt_pdf = models.FileField(upload_to="receipts/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class PayoutTranche(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payout = models.ForeignKey(Payout, on_delete=models.CASCADE)
    tranche = models.ForeignKey("disbursements.Tranche", on_delete=models.PROTECT)
