import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BeneficiaryProfile
from apps.disbursements.models import Schedule, Tranche
from apps.organizations.models import Organization
from apps.treasury.models import FxQuote, LedgerEntry
from apps.wallets.models import Wallet


@pytest.mark.django_db
def test_schedule_list_detail_wizard_and_isolation():
    admin1 = User.objects.create_user(
        email="org1sched@example.test",
        password="StrongPassword123!",
        full_name="Org1 Admin",
        role="ORG_ADMIN",
    )
    wallet1 = Wallet.objects.create(
        owner_type="ORG_TREASURY",
        public_key="GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF",
        status="TRUSTLINE_READY",
    )
    org1 = Organization.objects.create(
        name="Org1",
        slug="org1-sched",
        type="SCHOLARSHIP_BOARD",
        admin=admin1,
        kyb_status="VERIFIED",
        treasury_wallet=wallet1,
    )
    LedgerEntry.objects.create(
        account_key=f"org:{org1.id}:usdt",
        currency="USDT",
        amount=Decimal("1000.0000000"),
    )
    FxQuote.objects.create(
        rate_ngn_per_usdt=Decimal("1500.00"),
        valid_until=timezone.now() + timedelta(hours=1),
    )

    student = User.objects.create_user(
        email="stud1@example.test",
        password="StrongPassword123!",
        full_name="Student One",
        role="BENEFICIARY",
    )
    stud_wallet = Wallet.objects.create(
        owner_type="BENEFICIARY",
        public_key="GBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBN4S",
        status="TRUSTLINE_READY",
    )
    profile = BeneficiaryProfile.objects.create(
        user=student,
        organization=org1,
        legal_name="Student One",
        status="APPROVED",
        wallet=stud_wallet,
    )

    admin2 = User.objects.create_user(
        email="org2sched@example.test",
        password="StrongPassword123!",
        full_name="Org2 Admin",
        role="ORG_ADMIN",
    )
    Organization.objects.create(
        name="Org2",
        slug="org2-sched",
        type="SCHOLARSHIP_BOARD",
        admin=admin2,
        kyb_status="VERIFIED",
    )

    client1 = Client()
    client1.force_login(admin1)

    assert client1.get("/org/schedules/").status_code == 200
    wiz_get = client1.get("/org/schedules/new/")
    assert wiz_get.status_code == 200
    assert b"Student One" in wiz_get.content

    # Invalid POST (past start_at)
    bad_post = client1.post(
        "/org/schedules/new/",
        {
            "request_key": str(uuid.uuid4()),
            "profiles": [str(profile.id)],
            "mode": "ONE_TIME",
            "denomination": "FIXED_USDT",
            "amount": "10.00",
            "frequency": "MONTHLY",
            "cycles": "1",
            "start_at": (timezone.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
        },
    )
    assert bad_post.status_code == 200

    # Valid POST + double-submit idempotency
    req_key = str(uuid.uuid4())
    payload = {
        "request_key": req_key,
        "profiles": [str(profile.id)],
        "mode": "ONE_TIME",
        "denomination": "FIXED_USDT",
        "amount": "10.00",
        "frequency": "MONTHLY",
        "cycles": "1",
        "start_at": (timezone.now() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
        "note": "Test Stipend",
    }
    ok1 = client1.post("/org/schedules/new/", payload)
    ok2 = client1.post("/org/schedules/new/", payload)
    assert ok1.status_code == 302
    assert ok2.status_code == 302
    assert Schedule.objects.filter(organization=org1).count() == 1

    sched = Schedule.objects.get(organization=org1)
    assert Tranche.objects.filter(schedule=sched).count() == 1
    assert client1.get(f"/org/schedules/{sched.id}/").status_code == 200

    # Other org gets 404
    client2 = Client()
    client2.force_login(admin2)
    assert client2.get(f"/org/schedules/{sched.id}/").status_code == 404
