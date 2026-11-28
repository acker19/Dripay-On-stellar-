import hashlib
import hmac
import json
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from apps.integrations.models import DemoSettings
from apps.treasury.models import FxQuote


class PayoutProviderError(Exception):
    """A payout submission could not be confirmed and should be retried idempotently."""


class MockFxRateProvider:
    def get_quote(self):
        base_rate = Decimal(str(getattr(settings, "MOCK_FX_BASE_NGN_PER_USDT", 1600)))
        now = timezone.now()
        bucket = int(now.timestamp()) // 60
        wobble_fraction = Decimal(int(hashlib.sha256(str(bucket).encode()).hexdigest()[:8], 16)) / Decimal(4294967295)
        rate = (base_rate * (Decimal(1) + (wobble_fraction - Decimal("0.5")) * Decimal("0.01"))).quantize(
            Decimal("0.0000001")
        )
        if settings.DEMO_MODE:
            override = DemoSettings.objects.filter(pk=1).values_list("fx_rate_override", flat=True).first()
            if override is not None:
                rate = override
        return FxQuote.objects.create(
            pair="NGN_USDT",
            rate_ngn_per_usdt=rate,
            provider="mock",
            valid_until=now + timedelta(minutes=15),
            provider_quote_id=f"mock-{int(now.timestamp())}",
        )


class MockPayoutProvider:
    def bank_list(self):
        return [
            ("999", "Mock Bank"),
            ("998", "Demo Bank"),
            ("997", "Scholarship Test Bank"),
        ]

    def name_enquiry(self, bank_code, account_number, expected_name="Test Beneficiary"):
        if len(account_number) != 10 or account_number.endswith("0000"):
            return None
        if account_number.endswith("9999"):
            return "Different Account Holder"
        return expected_name

    def payout(self, bank_code, account_number, amount_ngn, idempotency_key=None):
        import uuid

        reference_id = uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key).hex if idempotency_key else uuid.uuid4().hex
        ref = f"MOCK-{reference_id[:12].upper()}"
        status = "FAILED" if account_number.endswith("8888") else "PROCESSING"
        return ref, status

    def get_status(self, ref):
        return "SUCCESS"


class MockKycProvider:
    def verify_national_id(self, number, name):
        return len(number) == 11 and number.isdigit()


class MockNotifier:
    def send_email(self, user, subject, body):
        from apps.core.models import NotificationLog

        return NotificationLog.objects.create(
            user=user,
            channel="EMAIL",
            destination=user.email,
            subject=subject,
            body=body,
            sent_at=timezone.now(),
        )

    def send_sms(self, user, body):
        from apps.core.models import NotificationLog

        return NotificationLog.objects.create(
            user=user,
            channel="SMS",
            destination=user.phone,
            subject="Dripay update",
            body=body,
            sent_at=timezone.now(),
        )


class MockKybProvider:
    def check(self, organization_kyb):
        auto_approve = settings.KYB_AUTO_APPROVE
        if settings.DEMO_MODE:
            override = DemoSettings.objects.filter(pk=1).values_list("kyb_auto_approve_override", flat=True).first()
            if override is not None:
                auto_approve = override
        if auto_approve:
            return "VERIFIED"
        return "SUBMITTED"


class MockDepositProvider:
    def create_virtual_account(self, organization):
        digits = str(int(organization.id.hex[-8:], 16)).zfill(8)[-8:]
        return "10" + digits, "Mock Dripay Bank"

    def sign_webhook(self, payload):
        secret = settings.WEBHOOK_SECRET or settings.SECRET_KEY
        return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()

    def parse_webhook(self, payload, signature):
        expected = self.sign_webhook(payload)
        if not hmac.compare_digest(expected, signature):
            raise ValueError("Invalid deposit webhook signature.")
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise TypeError("Invalid deposit webhook payload.")
        return data

    def build_mock_webhook(self, organization, amount_ngn):
        import uuid

        payload = json.dumps(
            {
                "organization_id": str(organization.id),
                "amount_ngn": str(amount_ngn),
                "reference": f"MOCK-{uuid.uuid4().hex.upper()}",
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return payload, self.sign_webhook(payload)


def get_fx_provider():
    if settings.FX_PROVIDER != "mock":
        raise ImproperlyConfigured(f"Unsupported FX provider: {settings.FX_PROVIDER}")
    return MockFxRateProvider()


def get_payout_provider():
    if settings.PAYOUT_PROVIDER != "mock":
        raise ImproperlyConfigured(f"Unsupported payout provider: {settings.PAYOUT_PROVIDER}")
    return MockPayoutProvider()


def get_deposit_provider():
    if settings.DEPOSIT_PROVIDER != "mock":
        raise ImproperlyConfigured(f"Unsupported deposit provider: {settings.DEPOSIT_PROVIDER}")
    return MockDepositProvider()


def get_kyc_provider():
    if settings.KYC_PROVIDER != "mock":
        raise ImproperlyConfigured(f"Unsupported KYC provider: {settings.KYC_PROVIDER}")
    return MockKycProvider()


def get_kyb_provider():
    if settings.KYB_PROVIDER != "mock":
        raise ImproperlyConfigured(f"Unsupported KYB provider: {settings.KYB_PROVIDER}")
    return MockKybProvider()


def get_notifier():
    return MockNotifier()
