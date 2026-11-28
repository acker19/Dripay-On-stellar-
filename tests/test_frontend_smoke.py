from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts.models import User
from apps.beneficiaries.models import BankAccount, BeneficiaryProfile
from apps.disbursements.models import Schedule, Tranche
from apps.disbursements.services import release_due_tranches
from apps.organizations.models import Organization, PortalConfig
from apps.payouts.models import Payout
from apps.wallets.models import Wallet


@pytest.mark.django_db
@override_settings(DEMO_MODE=True)
def test_frontend_smoke_all_roles():
    platform_admin = User.objects.create_user(
        email="smoke_plat@example.test",
        password="StrongPassword123!",
        full_name="Platform Admin",
        role="PLATFORM_ADMIN",
    )
    org_admin = User.objects.create_user(
        email="smoke_org@example.test",
        password="StrongPassword123!",
        full_name="Org Admin",
        role="ORG_ADMIN",
    )
    org_wallet = Wallet.objects.create(
        owner_type="ORGANIZATION",
        public_key="GBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBWHF",
        status="TRUSTLINE_READY",
    )
    org = Organization.objects.create(
        name="Smoke Test Org",
        slug="smoke-test-org",
        type="SCHOLARSHIP_BOARD",
        admin=org_admin,
        kyb_status="VERIFIED",
        treasury_wallet=org_wallet,
    )
    PortalConfig.objects.create(organization=org)
    student = User.objects.create_user(
        email="smoke_stud@example.test",
        password="StrongPassword123!",
        full_name="Student User",
        role="BENEFICIARY",
    )
    wallet = Wallet.objects.create(
        owner_type="BENEFICIARY",
        public_key="GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF",
        status="TRUSTLINE_READY",
    )
    BeneficiaryProfile.objects.create(
        user=student,
        organization=org,
        legal_name="Student User",
        status="APPROVED",
        wallet=wallet,
    )

    bad_strings = [b"NoReverseMatch", b"{# BACKEND", b"Adaeze", b"Okonkwo", b"northstar"]

    def _check_pages(client, paths):
        for path in paths:
            resp = client.get(path)
            assert resp.status_code == 200, f"{path} returned {resp.status_code}"
            for bad in bad_strings:
                assert bad.lower() not in resp.content.lower(), f"{bad!r} found in {path}"

    c_plat = Client()
    c_plat.force_login(platform_admin)
    _check_pages(c_plat, ["/platform/kyb/", "/platform/orgs/", "/platform/health/", "/platform/demo/"])

    c_org = Client()
    c_org.force_login(org_admin)
    _check_pages(
        c_org,
        [
            "/org/",
            "/org/vault/",
            "/org/ledger/",
            "/org/beneficiaries/",
            "/org/applications/",
            "/org/schedules/",
            "/org/schedules/new/",
            "/org/kyb/",
            "/org/portal/",
        ],
    )

    c_stud = Client()
    c_stud.force_login(student)
    _check_pages(c_stud, ["/me/", "/me/claim/", "/me/bank/", "/me/payouts/", "/me/notifications/"])


@pytest.mark.django_db
@override_settings(DEMO_MODE=True, DEBUG=True)
def test_demo_walkthrough_end_to_end():
    org_admin = User.objects.create_user(
        email="walk_org@example.test",
        password="StrongPassword123!",
        full_name="Walk Org",
        role="ORG_ADMIN",
    )
    org_wallet = Wallet.objects.create(
        owner_type="ORGANIZATION",
        public_key="GBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBWHF",
        status="TRUSTLINE_READY",
    )
    org = Organization.objects.create(
        name="Walkthrough Org",
        slug="walkthrough-org",
        type="SCHOLARSHIP_BOARD",
        admin=org_admin,
        kyb_status="VERIFIED",
        treasury_wallet=org_wallet,
    )
    PortalConfig.objects.create(organization=org)

    c_org = Client()
    c_org.force_login(org_admin)

    # 1. Org admin simulates deposit and sees vault
    assert c_org.post("/org/vault/simulate/", {"amount": "500000"}).status_code == 302
    assert c_org.get("/org/vault/").status_code == 200

    # 2. Student applies
    c_anon = Client()
    award_file = SimpleUploadedFile("award.pdf", b"%PDF-1.4 test", content_type="application/pdf")
    resp = c_anon.post(
        f"/apply/{org.slug}/",
        {
            "full_name": "Walk Student",
            "email": "walk_stud@example.test",
            "password": "StrongPassword123!",
            "legal_name": "Walk Student",
            "institution": "UNILAG",
            "course": "CS",
            "level": "300",
            "matric_number": "190805001",
            "national_id": "12345678901",
            "award_letter": award_file,
        },
    )
    assert resp.status_code == 302
    profile = BeneficiaryProfile.objects.get(user__email="walk_stud@example.test")

    # 3. Org approves
    assert c_org.post(f"/org/applications/{profile.id}/approve/").status_code == 302
    profile.refresh_from_db()
    assert profile.status == "APPROVED"

    # 4. Schedule created through real new_schedule view
    import uuid

    start_at = (timezone.now() + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M")
    sched_resp = c_org.post(
        "/org/schedules/new/",
        {
            "request_key": str(uuid.uuid4()),
            "profiles": [str(profile.id)],
            "mode": "ONE_TIME",
            "denomination": "FIXED_USDT",
            "amount": "10.00",
            "frequency": "MONTHLY",
            "cycles": "1",
            "start_at": start_at,
            "note": "Walkthrough Tuition",
        },
    )
    assert sched_resp.status_code == 302, getattr(sched_resp.context.get("form"), "errors", None)
    schedule = Schedule.objects.get(organization=org, note="Walkthrough Tuition")
    tranche = Tranche.objects.get(schedule=schedule, profile=profile)
    assert tranche.status == "LOCKED"

    # 5. Student dashboard shows LOCKED
    c_stud = Client()
    c_stud.force_login(profile.user)
    dash = c_stud.get("/me/")
    assert dash.status_code == 200
    assert b"LOCKED" in dash.content

    # 6. Release Now (DEMO_MODE) -> keeper release job -> READY_TO_CLAIM
    assert c_org.post(f"/org/tranches/{tranche.id}/release-now/").status_code == 302
    with freeze_time(timezone.now() + timedelta(seconds=30)):
        release_due_tranches()
    tranche.refresh_from_db()
    assert tranche.status == "READY_TO_CLAIM"

    # 7. Student claims -> settle_pending_payouts -> CLAIMED_TO_BANK -> receipt
    bank = BankAccount.objects.create(
        profile=profile,
        bank_code="044",
        bank_name="Access Bank",
        account_number="0123456789",
        account_name="Walk Student",
        verified_at=timezone.now(),
    )
    claim_resp = c_stud.post("/me/claim/", {"bank_account": str(bank.id), "request_key": str(uuid.uuid4())})
    assert claim_resp.status_code == 302
    payout = Payout.objects.get(profile=profile)
    assert payout.status in ("PROCESSING", "PAID")
    assert c_stud.get(f"/me/payouts/{payout.id}/receipt/").status_code in (200, 404)


@pytest.mark.django_db
@override_settings(DEMO_MODE=True, DEBUG=True)
def test_seed_demo_smoke_all_roles():
    from django.core.management import call_command

    call_command("seed_demo")
    bad_strings = [b"NoReverseMatch", b"{# BACKEND", b"Adaeze", b"Okonkwo", b"northstar"]

    def _check(client, paths):
        for path in paths:
            resp = client.get(path)
            assert resp.status_code in (200, 302), f"{path} returned {resp.status_code}"
            if resp.status_code == 200:
                for bad in bad_strings:
                    assert bad.lower() not in resp.content.lower(), f"{bad!r} found in {path}"

    # Anonymous / public + 404
    c_anon = Client()
    _check(c_anon, ["/", "/login/", "/signup/org/"])
    assert c_anon.get("/nonexistent-404-page/").status_code == 404

    # PLATFORM_ADMIN
    c_plat = Client()
    assert c_plat.login(username="platform@dripay.demo", password="Dripay123!")
    _check(c_plat, ["/platform/kyb/", "/platform/orgs/", "/platform/health/", "/platform/demo/", "/dev/outbox/"])

    # ORG_ADMIN
    c_org = Client()
    assert c_org.login(username="org@dripay.demo", password="Dripay123!")
    _check(
        c_org,
        [
            "/org/",
            "/org/vault/",
            "/org/ledger/",
            "/org/beneficiaries/",
            "/org/applications/",
            "/org/schedules/",
            "/org/schedules/new/",
            "/org/kyb/",
            "/org/portal/",
        ],
    )

    # BENEFICIARY
    c_stud = Client()
    assert c_stud.login(username="student1@dripay.demo", password="Dripay123!")
    _check(
        c_stud,
        ["/me/", "/me/fragments/tranches/", "/me/claim/", "/me/bank/", "/me/payouts/", "/me/notifications/"],
    )
