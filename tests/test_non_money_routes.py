from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BankAccount, BeneficiaryProfile
from apps.disbursements.models import Schedule, Tranche
from apps.organizations.models import Organization
from apps.treasury.models import Deposit, LedgerEntry


@pytest.mark.django_db
def test_non_money_routes_access_and_isolation():
    admin1 = User.objects.create_user(
        email="nm_org1@example.test",
        password="StrongPassword123!",
        full_name="Org 1",
        role="ORG_ADMIN",
    )
    org1 = Organization.objects.create(
        name="NM Org 1",
        slug="nm-org-1",
        type="SCHOLARSHIP_BOARD",
        admin=admin1,
        kyb_status="VERIFIED",
    )
    admin2 = User.objects.create_user(
        email="nm_org2@example.test",
        password="StrongPassword123!",
        full_name="Org 2",
        role="ORG_ADMIN",
    )
    Organization.objects.create(
        name="NM Org 2",
        slug="nm-org-2",
        type="SCHOLARSHIP_BOARD",
        admin=admin2,
        kyb_status="VERIFIED",
    )
    stud1 = User.objects.create_user(
        email="nm_stud1@example.test",
        password="StrongPassword123!",
        full_name="Stud 1",
        role="BENEFICIARY",
    )
    profile1 = BeneficiaryProfile.objects.create(
        user=stud1,
        organization=org1,
        legal_name="Stud 1",
        status="SUBMITTED",
    )
    stud2 = User.objects.create_user(
        email="nm_stud2@example.test",
        password="StrongPassword123!",
        full_name="Stud 2",
        role="BENEFICIARY",
    )
    BeneficiaryProfile.objects.create(
        user=stud2,
        organization=org1,
        legal_name="Stud 2",
        status="APPROVED",
    )
    schedule = Schedule.objects.create(
        organization=org1,
        denomination="USDT",
        amount_per_tranche=Decimal("10.0000000"),
        frequency="ONE_TIME",
        start_at=timezone.now() + timedelta(days=1),
        created_by=admin1,
        status="ACTIVE",
    )
    tranche1 = Tranche.objects.create(
        schedule=schedule,
        profile=profile1,
        index=1,
        usdt_locked=Decimal("10.0000000"),
        unlock_at=timezone.now() + timedelta(days=1),
        status="LOCKED",
        idempotency_key="nm-k1",
    )
    deposit1 = Deposit.objects.create(
        organization=org1,
        amount_ngn=Decimal("50000.00"),
        status="CREDITED",
    )
    LedgerEntry.objects.create(
        account_key=f"org:{org1.id}:vault",
        currency="USDT",
        amount=Decimal("10.0000000"),
        kind="DEPOSIT",
        ref_id="=SUM(A1:A2)",
    )
    bank1 = BankAccount.objects.create(
        profile=profile1,
        bank_code="044",
        bank_name="Access Bank",
        account_number="0123456789",
        account_name="Stud 1",
        verified_at=timezone.now(),
    )

    c_org1 = Client()
    c_org1.force_login(admin1)
    c_org2 = Client()
    c_org2.force_login(admin2)
    c_stud1 = Client()
    c_stud1.force_login(stud1)
    c_stud2 = Client()
    c_stud2.force_login(stud2)

    # Org routes: 200/302 for owner, 404 for other org and student
    assert c_org1.get(f"/org/applications/{profile1.id}/drawer/").status_code == 200
    assert c_org2.get(f"/org/applications/{profile1.id}/drawer/").status_code == 404
    assert c_stud1.get(f"/org/applications/{profile1.id}/drawer/").status_code == 404

    assert c_org1.post(f"/org/applications/{profile1.id}/approve/").status_code == 302
    assert c_org2.post(f"/org/applications/{profile1.id}/approve/").status_code == 404
    assert c_org1.post(f"/org/applications/{profile1.id}/request-changes/", {"note": "blurry"}).status_code == 302

    assert c_org1.get(f"/org/deposits/{deposit1.id}/receipt/").status_code == 200
    assert c_org2.get(f"/org/deposits/{deposit1.id}/receipt/").status_code == 404

    csv_resp = c_org1.get("/org/ledger/export/")
    assert csv_resp.status_code == 200
    assert b"'=SUM(A1:A2)" in csv_resp.content
    assert c_stud1.get("/org/ledger/export/").status_code == 404

    # Beneficiary routes: 200/302 for owner, 404 for other student and org admin
    assert c_stud1.get(f"/me/tranches/{tranche1.id}/").status_code == 200
    assert c_stud2.get(f"/me/tranches/{tranche1.id}/").status_code == 404
    assert c_org1.get(f"/me/tranches/{tranche1.id}/").status_code == 404

    assert c_stud1.get("/me/notifications/").status_code == 200
    assert c_stud1.post("/me/notifications/mark-all-read/").status_code == 302

    assert c_stud1.post("/me/bank/verify/", {"bank_code": "044", "account_number": "0123456789"}).status_code == 200
    assert c_stud2.post(f"/me/bank/{bank1.id}/delete/").status_code == 404
    assert c_stud1.post(f"/me/bank/{bank1.id}/delete/").status_code == 302
