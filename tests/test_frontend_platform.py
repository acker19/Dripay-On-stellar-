import pytest
from django.test import Client, override_settings

from apps.accounts.models import User
from apps.organizations.models import Organization


@pytest.mark.django_db
def test_platform_pages_role_access_and_org_ledger_beneficiaries():
    platform_admin = User.objects.create_user(
        email="plat_admin@example.test",
        password="StrongPassword123!",
        full_name="Platform Admin",
        role="PLATFORM_ADMIN",
    )
    org_admin = User.objects.create_user(
        email="org_admin_p@example.test",
        password="StrongPassword123!",
        full_name="Org Admin",
        role="ORG_ADMIN",
    )
    Organization.objects.create(
        name="Platform Test Org",
        slug="platform-test-org",
        type="SCHOLARSHIP_BOARD",
        admin=org_admin,
        kyb_status="SUBMITTED",
    )
    student = User.objects.create_user(
        email="stud_p@example.test",
        password="StrongPassword123!",
        full_name="Student User",
        role="BENEFICIARY",
    )

    p_client = Client()
    p_client.force_login(platform_admin)
    for path in ["/platform/kyb/", "/platform/orgs/", "/platform/health/"]:
        assert p_client.get(path).status_code == 200

    with override_settings(DEMO_MODE=True):
        assert p_client.get("/platform/demo/").status_code == 200

    # Non-platform-admin roles get 404
    for user in (org_admin, student):
        c = Client()
        c.force_login(user)
        for path in ["/platform/kyb/", "/platform/orgs/", "/platform/health/", "/platform/demo/"]:
            assert c.get(path).status_code == 404

    # Org admin can access org ledger and beneficiaries
    o_client = Client()
    o_client.force_login(org_admin)
    assert o_client.get("/org/ledger/").status_code == 200
    assert o_client.get("/org/beneficiaries/").status_code == 200


@pytest.mark.django_db
@override_settings(DEMO_MODE=False)
def test_platform_demo_rejected_when_demo_mode_false():
    platform_admin = User.objects.create_user(
        email="plat_admin2@example.test",
        password="StrongPassword123!",
        full_name="Platform Admin 2",
        role="PLATFORM_ADMIN",
    )
    client = Client()
    client.force_login(platform_admin)
    assert client.get("/platform/demo/").status_code == 404
    assert client.post("/platform/demo/", {"action": "run_keeper"}).status_code == 404
