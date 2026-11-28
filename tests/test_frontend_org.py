import pytest
from django.test import Client

from apps.accounts.models import User
from apps.beneficiaries.models import BeneficiaryProfile
from apps.organizations.models import Organization, PortalConfig


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    [
        "/org/",
        "/org/vault/",
        "/org/applications/",
        "/org/portal/",
        "/org/kyb/",
    ],
)
def test_org_pages_access_and_isolation(path):
    org_admin = User.objects.create_user(
        email="org1@example.test",
        password="StrongPassword123!",
        full_name="Org One Admin",
        role="ORG_ADMIN",
    )
    org1 = Organization.objects.create(
        name="Org One",
        slug="org-one",
        type="SCHOLARSHIP_BOARD",
        admin=org_admin,
        kyb_status="VERIFIED",
    )
    PortalConfig.objects.create(organization=org1, welcome_text="Org One Portal")

    other_admin = User.objects.create_user(
        email="org2@example.test",
        password="StrongPassword123!",
        full_name="Org Two Admin",
        role="ORG_ADMIN",
    )
    org2 = Organization.objects.create(
        name="Org Two",
        slug="org-two",
        type="SCHOLARSHIP_BOARD",
        admin=other_admin,
        kyb_status="VERIFIED",
    )
    student2 = User.objects.create_user(
        email="student2@example.test",
        password="StrongPassword123!",
        full_name="Secret Org2 Student",
        role="BENEFICIARY",
    )
    BeneficiaryProfile.objects.create(
        user=student2,
        organization=org2,
        legal_name="Secret Org2 Student",
        status="PENDING",
    )

    student_client = Client()
    student_client.force_login(student2)
    assert student_client.get(path).status_code in (302, 404)

    org1_client = Client()
    org1_client.force_login(org_admin)
    resp = org1_client.get(path)
    assert resp.status_code == 200
    assert b"Secret Org2 Student" not in resp.content
