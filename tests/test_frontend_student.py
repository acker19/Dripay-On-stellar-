from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BeneficiaryProfile
from apps.disbursements.models import Schedule, Tranche
from apps.organizations.models import Organization
from apps.payouts.models import BankAccount, Payout
from apps.wallets.models import Wallet


@pytest.mark.django_db
def test_student_pages_and_isolation():
    admin = User.objects.create_user(
        email="org_stud@example.test",
        password="StrongPassword123!",
        full_name="Org Admin",
        role="ORG_ADMIN",
    )
    org = Organization.objects.create(
        name="Stud Org",
        slug="stud-org",
        type="SCHOLARSHIP_BOARD",
        admin=admin,
        kyb_status="VERIFIED",
    )
    student1 = User.objects.create_user(
        email="stud1_me@example.test",
        password="StrongPassword123!",
        full_name="Student One",
        role="BENEFICIARY",
    )
    wallet1 = Wallet.objects.create(
        owner_type="BENEFICIARY",
        public_key="GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF",
        status="TRUSTLINE_READY",
    )
    profile1 = BeneficiaryProfile.objects.create(
        user=student1,
        organization=org,
        legal_name="Student One",
        status="APPROVED",
        wallet=wallet1,
    )
    student2 = User.objects.create_user(
        email="stud2_me@example.test",
        password="StrongPassword123!",
        full_name="Student Two",
        role="BENEFICIARY",
    )
    profile2 = BeneficiaryProfile.objects.create(
        user=student2,
        organization=org,
        legal_name="Student Two",
        status="APPROVED",
    )
    schedule = Schedule.objects.create(
        organization=org,
        denomination="USDT",
        amount_per_tranche=Decimal("50.0000000"),
        frequency="ONE_TIME",
        start_at=timezone.now(),
        created_by=admin,
        status="ACTIVE",
        note="Tuition Support",
    )
    Tranche.objects.create(
        schedule=schedule,
        profile=profile1,
        index=1,
        usdt_locked=Decimal("50.0000000"),
        unlock_at=timezone.now() + timedelta(days=5),
        status="LOCKED",
    )
    bank2 = BankAccount.objects.create(
        profile=profile2,
        bank_code="044",
        bank_name="Access Bank",
        account_number="0123456789",
        account_name="Student Two",
        verified_at=timezone.now(),
    )
    payout2 = Payout.objects.create(
        profile=profile2,
        bank_account=bank2,
        amount_ngn=Decimal("50000.00"),
        status="PAID",
    )

    client1 = Client()
    client1.force_login(student1)

    for path in ["/me/", "/me/claim/", "/me/bank/", "/me/payouts/"]:
        assert client1.get(path).status_code == 200

    frag = client1.get("/me/fragments/tranches/", HTTP_HX_REQUEST="true")
    assert frag.status_code == 200
    assert b"Tuition Support" in frag.content

    # Another student's payout receipt returns 404
    assert client1.get(f"/me/payouts/{payout2.id}/receipt/").status_code == 404
