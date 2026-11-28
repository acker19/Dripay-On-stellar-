import uuid

from django.db import models

from apps.accounts.models import User
from apps.beneficiaries.models import BeneficiaryProfile
from apps.organizations.models import Organization
from apps.treasury.models import FxQuote, StellarTx


class Schedule(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE)
    mode = models.CharField(max_length=24, default="ONE_TIME")
    denomination = models.CharField(max_length=24)
    amount_per_tranche = models.DecimalField(max_digits=24, decimal_places=7)
    frequency = models.CharField(max_length=24)
    start_at = models.DateTimeField()
    cycles = models.PositiveSmallIntegerField(default=1)
    note = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=24, default="DRAFT")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    fx_buffer_pct = models.DecimalField(max_digits=5, decimal_places=2, default="2.50")
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class ScheduleBeneficiary(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(Schedule, on_delete=models.CASCADE)
    profile = models.ForeignKey(BeneficiaryProfile, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class Tranche(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(Schedule, on_delete=models.CASCADE)
    profile = models.ForeignKey(BeneficiaryProfile, on_delete=models.CASCADE)
    index = models.PositiveIntegerField()
    unlock_at = models.DateTimeField()
    ngn_target = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    usdt_locked = models.DecimalField(max_digits=24, decimal_places=7)
    balance_id = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=24, default="PENDING_LOCK")
    idempotency_key = models.CharField(max_length=160, unique=True)
    lock_tx = models.ForeignKey(StellarTx, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    release_tx = models.ForeignKey(StellarTx, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    clawback_tx = models.ForeignKey(StellarTx, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    fx_quote = models.ForeignKey(FxQuote, null=True, blank=True, on_delete=models.PROTECT)
    usdt_to_platform = models.DecimalField(max_digits=24, decimal_places=7, default="0")
    usdt_excess_returned = models.DecimalField(max_digits=24, decimal_places=7, default="0")
    ngn_credited = models.DecimalField(max_digits=18, decimal_places=2, default="0")
    needs_attention = models.BooleanField(default=False)
    pending_early_release_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class TrancheChainEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tranche = models.ForeignKey(Tranche, on_delete=models.CASCADE, related_name="chain_events")
    tx = models.ForeignKey(StellarTx, on_delete=models.PROTECT)
    previous_balance_id = models.CharField(max_length=64, blank=True)
    new_balance_id = models.CharField(max_length=64, blank=True)
    previous_unlock_at = models.DateTimeField(null=True, blank=True)
    new_unlock_at = models.DateTimeField(null=True, blank=True)
    action = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
