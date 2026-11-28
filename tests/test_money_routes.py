from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BeneficiaryProfile
from apps.disbursements.models import Schedule, Tranche
from apps.organizations.models import Organization
from apps.treasury.models import LedgerEntry
from apps.wallets.models import Wallet


@pytest.mark.django_db
@override_settings(DEMO_MODE=True)
def test_money_routes_security_and_idempotency():
    admin1 = User.objects.create_user(
        email="m_org1@example.test",
        password="StrongPassword123!",
        full_name="Org 1",
        role="ORG_ADMIN",
    )
    org_wallet = Wallet.objects.create(
        owner_type="ORGANIZATION",
        public_key="GBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBWHF",
        status="TRUSTLINE_READY",
    )
    org1 = Organization.objects.create(
        name="Money Org 1",
        slug="money-org-1",
        type="SCHOLARSHIP_BOARD",
        admin=admin1,
        kyb_status="VERIFIED",
        treasury_wallet=org_wallet,
    )
    admin2 = User.objects.create_user(
        email="m_org2@example.test",
        password="StrongPassword123!",
        full_name="Org 2",
        role="ORG_ADMIN",
    )
    Organization.objects.create(
        name="Money Org 2",
        slug="money-org-2",
        type="SCHOLARSHIP_BOARD",
        admin=admin2,
        kyb_status="VERIFIED",
    )
    student = User.objects.create_user(
        email="m_stud@example.test",
        password="StrongPassword123!",
        full_name="Student",
        role="BENEFICIARY",
    )
    wallet = Wallet.objects.create(
        owner_type="BENEFICIARY",
        public_key="GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF",
        status="TRUSTLINE_READY",
    )
    profile = BeneficiaryProfile.objects.create(
        user=student,
        organization=org1,
        legal_name="Student",
        status="APPROVED",
        wallet=wallet,
    )
    schedule = Schedule.objects.create(
        organization=org1,
        denomination="USDT",
        amount_per_tranche=Decimal("10.0000000"),
        frequency="ONE_TIME",
        start_at=timezone.now() + timedelta(days=10),
        created_by=admin1,
        status="ACTIVE",
    )
    tranche_far = Tranche.objects.create(
        schedule=schedule,
        profile=profile,
        index=1,
        usdt_locked=Decimal("10.0000000"),
        unlock_at=timezone.now() + timedelta(days=10),
        status="LOCKED",
        idempotency_key="k1",
    )
    tranche_soon = Tranche.objects.create(
        schedule=schedule,
        profile=profile,
        index=2,
        usdt_locked=Decimal("10.0000000"),
        unlock_at=timezone.now() + timedelta(seconds=30),
        status="LOCKED",
        idempotency_key="k2",
    )

    c1 = Client()
    c1.force_login(admin1)
    c2 = Client()
    c2.force_login(admin2)
    cs = Client()
    cs.force_login(student)

    # Wrong org -> 404
    assert c2.post(f"/org/tranches/{tranche_far.id}/clawback/confirm/", {"reason": "test"}).status_code == 404
    assert c2.post(f"/org/tranches/{tranche_far.id}/release-now/").status_code == 404
    assert c2.post(f"/org/schedules/{schedule.id}/retry/").status_code == 404

    # Wrong role -> 404
    assert cs.post("/org/vault/simulate/", {"amount": "10000"}).status_code == 404
    assert cs.post(f"/org/tranches/{tranche_far.id}/clawback/confirm/", {"reason": "test"}).status_code == 404

    # Vault simulate success
    assert c1.post("/org/vault/simulate/", {"amount": "50000"}).status_code == 302
    assert LedgerEntry.objects.filter(account_key__startswith=f"org:{org1.id}:").exists()

    # Clawback refused inside cutoff window
    c1.post(f"/org/tranches/{tranche_soon.id}/clawback/confirm/", {"reason": "too late"})
    tranche_soon.refresh_from_db()
    assert tranche_soon.status == "LOCKED"

    # Clawback success + double submit has one effect
    c1.post(f"/org/tranches/{tranche_far.id}/clawback/confirm/", {"reason": "withdrawn"})
    tranche_far.refresh_from_db()
    assert tranche_far.status == "CLAWED_BACK"
    count_after_first = LedgerEntry.objects.filter(account_key__startswith=f"org:{org1.id}:").count()
    c1.post(f"/org/tranches/{tranche_far.id}/clawback/confirm/", {"reason": "withdrawn"})
    assert LedgerEntry.objects.filter(account_key__startswith=f"org:{org1.id}:").count() == count_after_first

    # Release Now returns 404 when DEMO_MODE is False
    with override_settings(DEMO_MODE=False):
        assert c1.post(f"/org/tranches/{tranche_soon.id}/release-now/").status_code == 404
        assert c1.post("/org/vault/simulate/", {"amount": "10000"}).status_code == 404
