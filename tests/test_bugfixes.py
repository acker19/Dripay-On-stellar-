import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BankAccount, BeneficiaryProfile
from apps.disbursements.models import Schedule, Tranche
from apps.organizations.models import Organization
from apps.wallets.models import Wallet


@pytest.mark.django_db
@override_settings(DEMO_MODE=True, DEBUG=True)
def test_bank_add_valid_mismatch_and_invalid():
    cache.clear()
    call_command("seed_demo")
    c = Client()
    assert c.login(username="student1@dripay.demo", password="Dripay123!")

    from apps.payouts.forms import MOCK_BANKS

    bank_code = MOCK_BANKS[0][0]

    # Valid 10-digit number
    resp_ok = c.post("/me/bank/", {"bank_code": bank_code, "account_number": "0123456788"})
    assert resp_ok.status_code == 302, resp_ok.context["form"].errors
    assert BankAccount.objects.filter(account_number="0123456788", verified_at__isnull=False).exists()

    # Mismatch (...9999)
    resp_mismatch = c.post("/me/bank/", {"bank_code": bank_code, "account_number": "0123459999"})
    assert resp_mismatch.status_code == 200
    assert b"text-danger" in resp_mismatch.content

    # Invalid (...0000)
    resp_invalid = c.post("/me/bank/", {"bank_code": bank_code, "account_number": "0123450000"})
    assert resp_invalid.status_code == 200
    assert b"text-danger" in resp_invalid.content


@pytest.mark.django_db
@override_settings(DEMO_MODE=True, DEBUG=True)
def test_claim_ratelimit_returns_friendly_429():
    cache.clear()
    call_command("seed_demo")
    c = Client()
    assert c.login(username="student1@dripay.demo", password="Dripay123!")

    for _ in range(10):
        c.post("/me/claim/", {"request_key": str(uuid.uuid4())})

    resp = c.post("/me/claim/", {"request_key": str(uuid.uuid4())})
    assert resp.status_code == 429
    assert b"Too many attempts. Please wait a minute and try again." in resp.content


@pytest.mark.django_db
@override_settings(DEMO_MODE=True)
def test_schedule_detail_buttons_resolve_and_do_not_404():
    admin = User.objects.create_user(
        email="sd_org@example.test",
        password="StrongPassword123!",
        full_name="SD Org",
        role="ORG_ADMIN",
    )
    org = Organization.objects.create(
        name="SD Org",
        slug="sd-org",
        type="SCHOLARSHIP_BOARD",
        admin=admin,
        kyb_status="VERIFIED",
    )
    student = User.objects.create_user(
        email="sd_stud@example.test",
        password="StrongPassword123!",
        full_name="SD Stud",
        role="BENEFICIARY",
    )
    wallet = Wallet.objects.create(
        owner_type="BENEFICIARY",
        public_key="GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF",
        status="TRUSTLINE_READY",
    )
    profile = BeneficiaryProfile.objects.create(
        user=student,
        organization=org,
        legal_name="SD Stud",
        status="APPROVED",
        wallet=wallet,
    )
    schedule = Schedule.objects.create(
        organization=org,
        denomination="USDT",
        amount_per_tranche=Decimal("10.0000000"),
        frequency="ONE_TIME",
        start_at=timezone.now() + timedelta(days=5),
        created_by=admin,
        status="ACTIVE",
    )
    tranche = Tranche.objects.create(
        schedule=schedule,
        profile=profile,
        index=1,
        usdt_locked=Decimal("10.0000000"),
        unlock_at=timezone.now() + timedelta(days=5),
        status="LOCKED",
        idempotency_key="sd-k1",
    )

    c = Client()
    c.force_login(admin)
    assert c.post(f"/org/schedules/{schedule.id}/retry/").status_code == 302
    assert c.post(f"/org/tranches/{tranche.id}/release-now/").status_code == 302
    assert c.post(f"/org/tranches/{tranche.id}/clawback/confirm/", {"reason": "test"}).status_code == 302
