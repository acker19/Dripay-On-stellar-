import pytest
from django.core.management import call_command
from django.test import Client, override_settings


@pytest.mark.django_db
@override_settings(DEMO_MODE=True, DEBUG=True)
def test_login_role_redirects_and_next_handling():
    call_command("seed_demo")

    for email, expected in [
        ("org@dripay.demo", "/org/"),
        ("student1@dripay.demo", "/me/"),
        ("platform@dripay.demo", "/platform/kyb/"),
    ]:
        c = Client()
        resp = c.post("/login/", {"username": email, "password": "Dripay123!"})
        assert resp.status_code == 302
        assert resp["Location"] == expected
        landing = c.get("/")
        assert landing.status_code == 200
        assert b"Go to dashboard" in landing.content
        assert expected.encode() in landing.content

    # Safe ?next= is honored
    c_next = Client()
    resp_next = c_next.post(
        "/login/?next=/org/vault/",
        {"username": "org@dripay.demo", "password": "Dripay123!"},
    )
    assert resp_next.status_code == 302
    assert resp_next["Location"] == "/org/vault/"

    # Malicious next=https://evil.com is ignored
    c_evil = Client()
    resp_evil = c_evil.post(
        "/login/?next=https://evil.com",
        {"username": "org@dripay.demo", "password": "Dripay123!"},
    )
    assert resp_evil.status_code == 302
    assert resp_evil["Location"] == "/org/"


@pytest.mark.django_db
def test_signup_org_errors_and_success():
    c = Client()
    bad = c.post(
        "/signup/org/",
        {
            "organization_name": "Bad Pass Org",
            "organization_type": "SCHOLARSHIP_BOARD",
            "full_name": "Test Admin",
            "email": "badpass@example.test",
            "phone": "",
            "password": "short",
        },
    )
    assert bad.status_code == 200
    assert b"text-danger" in bad.content

    good = c.post(
        "/signup/org/",
        {
            "organization_name": "Good Pass Org",
            "organization_type": "SCHOLARSHIP_BOARD",
            "full_name": "Test Admin",
            "email": "goodpass@example.test",
            "phone": "",
            "password": "StrongPassword123!",
        },
    )
    assert good.status_code == 302
    assert good["Location"] == "/org/"
    assert "_auth_user_id" in c.session
