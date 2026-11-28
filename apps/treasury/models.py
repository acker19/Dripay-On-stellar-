import uuid

from django.conf import settings
from django.db import models

from apps.organizations.models import Organization


class Deposit(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE)
    amount_ngn = models.DecimalField(max_digits=18, decimal_places=2)
    reference = models.CharField(max_length=80, unique=True)
    source = models.CharField(max_length=24, default="MOCK_TRANSFER")
    status = models.CharField(max_length=24, default="PENDING")
    virtual_account_number = models.CharField(max_length=10)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class FxQuote(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    pair = models.CharField(max_length=16, default="NGN_USDT")
    rate_ngn_per_usdt = models.DecimalField(max_digits=18, decimal_places=7)
    provider = models.CharField(max_length=32)
    quoted_at = models.DateTimeField(auto_now_add=True)
    valid_until = models.DateTimeField()
    provider_quote_id = models.CharField(max_length=80)


class StellarTx(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    purpose = models.CharField(max_length=24)
    hash = models.CharField(max_length=64, unique=True)
    idempotency_key = models.CharField(max_length=200, unique=True, null=True, blank=True)
    envelope_xdr = models.TextField(blank=True)
    status = models.CharField(max_length=24, default="PREPARED")
    result_code = models.CharField(max_length=32, blank=True)
    ledger = models.PositiveIntegerField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def explorer_url(self):
        return f"https://stellar.expert/explorer/testnet/tx/{self.hash}"


class Conversion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=24)
    quote = models.ForeignKey(FxQuote, on_delete=models.PROTECT)
    amount_in = models.DecimalField(max_digits=24, decimal_places=7)
    amount_out = models.DecimalField(max_digits=24, decimal_places=7)
    stellar_tx = models.ForeignKey(StellarTx, null=True, blank=True, on_delete=models.PROTECT)
    deposit = models.ForeignKey(Deposit, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class LedgerEntry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account_key = models.CharField(max_length=160)
    currency = models.CharField(max_length=8)
    amount = models.DecimalField(max_digits=24, decimal_places=7)
    kind = models.CharField(max_length=24)
    ref_type = models.CharField(max_length=40)
    ref_id = models.CharField(max_length=80)
    tx_hash = models.CharField(max_length=64, blank=True)
    memo = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def explorer_url(self):
        return settings.EXPLORER_TX_URL.format(hash=self.tx_hash) if self.tx_hash else ""
