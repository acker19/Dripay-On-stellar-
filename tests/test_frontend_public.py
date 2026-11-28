from datetime import timedelta
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BeneficiaryProfile
from apps.disbursements.models import Schedule, Tranche
from apps.organizations.models import Organization, PortalConfig


@pytest.mark.django_db
def test_landing_page_renders():
    client = Client()
    response = client.get("/")
    assert response.status_code == 200
    assert b"Dripay" in response.content


@pytest.mark.django_db
def test_login_get_invalid_and_valid_post():
    User.objects.create_user(
        email="org@example.test",
        password="StrongPassword123!",
        full_name="Org Admin",
        role="ORG_ADMIN",
    )
    client = Client()

    get_resp = client.get("/login/")
    assert get_resp.status_code == 200
    assert b'name="username"' in get_resp.content

    bad_resp = client.post("/login/", {"username": "org@example.test", "password": "wrong"})
    assert bad_resp.status_code == 200
    assert b"Please enter a correct" in bad_resp.content

    ok_resp = client.post("/login/", {"username": "org@example.test", "password": "StrongPassword123!"})
    assert ok_resp.status_code == 302


@pytest.mark.django_db
def test_signup_org_get_invalid_and_valid_post():
    client = Client()

    get_resp = client.get("/signup/org/")
    assert get_resp.status_code == 200
    assert b'name="organization_name"' in get_resp.content
    assert b'name="organization_type"' in get_resp.content

    bad_resp = client.post(
        "/signup/org/",
        {
            "full_name": "Board Admin",
            "email": "not-an-email",
            "password": "short",
            "organization_name": "Test Org",
            "organization_type": "SCHOLARSHIP_BOARD",
        },
    )
    assert bad_resp.status_code == 200
    assert b"Enter a valid email address" in bad_resp.content

    ok_resp = client.post(
        "/signup/org/",
        {
            "full_name": "Board Admin",
            "email": "board@example.test",
            "phone": "08000000000",
            "password": "StrongPassword123!",
            "organization_name": "Regional Scholarship Board",
            "organization_type": "SCHOLARSHIP_BOARD",
        },
    )
    assert ok_resp.status_code == 302
    assert ok_resp.url == "/org/"


@pytest.mark.django_db
def test_apply_get_invalid_and_valid_post(settings):
    settings.KEYVAULT_FERNET_KEY = Fernet.generate_key().decode()
    admin = User.objects.create_user(
        email="sponsor@example.test",
        password="StrongPassword123!",
        full_name="Sponsor Admin",
        role="ORG_ADMIN",
    )
    org = Organization.objects.create(
        name="Northstar Fund",
        slug="northstar-fund",
        type="SCHOLARSHIP_BOARD",
        admin=admin,
        kyb_status="VERIFIED",
    )
    PortalConfig.objects.create(
        organization=org,
        welcome_text="Welcome to Northstar",
        required_fields=["matric_number", "institution", "national_id"],
        is_accepting_applications=True,
    )
    client = Client()

    get_resp = client.get(f"/apply/{org.slug}/")
    assert get_resp.status_code == 200
    assert b"Northstar Fund" in get_resp.content
    assert b"Welcome to Northstar" in get_resp.content

    bad_resp = client.post(
        f"/apply/{org.slug}/",
        {
            "legal_name": "Student One",
            "email": "student@example.test",
            "password": "StrongPassword123!",
            "national_id": "123",
        },
    )
    assert bad_resp.status_code == 200
    assert b"Enter an 11-digit National ID." in bad_resp.content

    ok_resp = client.post(
        f"/apply/{org.slug}/",
        {
            "legal_name": "Student One",
            "email": "student@example.test",
            "password": "StrongPassword123!",
            "phone": "08000000000",
            "matric_number": "MAT-001",
            "institution": "Test University",
            "national_id": "12345678901",
            "award_letter": SimpleUploadedFile(
                "award.pdf",
                b"%PDF-1.7 scholarship award",
                content_type="application/pdf",
            ),
        },
    )
    assert ok_resp.status_code == 302
    assert ok_resp.url == "/me/"


@pytest.mark.django_db
def test_verify_tranche_renders_non_personal_fields():
    admin = User.objects.create_user(
        email="sponsor2@example.test",
        password="StrongPassword123!",
        full_name="Sponsor Two",
        role="ORG_ADMIN",
    )
    org = Organization.objects.create(
        name="Verify Fund",
        slug="verify-fund",
        type="SCHOLARSHIP_BOARD",
        admin=admin,
        kyb_status="VERIFIED",
    )
    student = User.objects.create_user(
        email="secret_student@example.test",
        password="StrongPassword123!",
        full_name="Secret Student Name",
        role="BENEFICIARY",
    )
    profile = BeneficiaryProfile.objects.create(
        user=student,
        organization=org,
        legal_name="Secret Student Name",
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
    )
    tranche = Tranche.objects.create(
        schedule=schedule,
        profile=profile,
        index=1,
        usdt_locked=Decimal("50.0000000"),
        unlock_at=timezone.now() + timedelta(days=7),
        status="LOCKED",
    )
    client = Client()
    resp = client.get(f"/verify/{tranche.id}/")
    assert resp.status_code == 200
    assert b"50.0000000 USDT" in resp.content
    assert b"Secret Student Name" not in resp.content
    assert b"secret_student@example.test" not in resp.content
