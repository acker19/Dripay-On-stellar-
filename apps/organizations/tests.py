from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.beneficiaries.models import BeneficiaryProfile
from apps.core.models import NotificationLog
from apps.disbursements.models import Schedule
from apps.organizations.models import Organization, OrganizationKyb, PortalConfig


class OrganizationSignupDashboardTests(TestCase):
    def test_scholarship_board_signup_shows_sponsor_navigation_and_setup_steps(self):
        response = self.client.post(
            "/signup/org/",
            {
                "full_name": "Board Admin",
                "email": "admin@scholarship.test",
                "phone": "",
                "password": "StrongPassword123!",
                "organization_name": "Regional Scholarship Board",
                "organization_type": "SCHOLARSHIP_BOARD",
            },
        )

        self.assertRedirects(response, "/org/")
        organization = Organization.objects.get(admin__email="admin@scholarship.test")
        self.assertEqual(organization.type, "SCHOLARSHIP_BOARD")

        response = self.client.get("/org/")

        self.assertContains(response, "Regional Scholarship Board")
        self.assertContains(response, "Scholarship board workspace")
        self.assertContains(response, 'href="/org/vault/">Fund vault</a>')
        self.assertContains(response, 'href="/org/applications/">Applications</a>')
        self.assertContains(response, "No disbursement schedules yet.")
        self.assertContains(response, f'href="/apply/{organization.slug}/">View application portal</a>')
        self.assertNotContains(response, 'href="/me/">For students</a>')

    @override_settings(KYB_AUTO_APPROVE=False, DEBUG=True, DEMO_MODE=True)
    def test_platform_can_verify_submitted_kyb_and_provision_treasury(self):
        platform_admin = User.objects.create_user(
            email="platform@scholarship.test",
            password="StrongPassword123!",
            full_name="Platform Reviewer",
            role="PLATFORM_ADMIN",
        )
        with TemporaryDirectory() as media_dir, override_settings(MEDIA_ROOT=media_dir):
            self.client.post(
                "/signup/org/",
                {
                    "full_name": "Board Admin",
                    "email": "board@scholarship.test",
                    "password": "StrongPassword123!",
                    "organization_name": "Review Board",
                    "organization_type": "SCHOLARSHIP_BOARD",
                },
            )
            organization = Organization.objects.get(admin__email="board@scholarship.test")
            response = self.client.post(
                "/org/kyb/",
                {
                    "registration_number": "RC-12345",
                    "tax_id": "TAX-123",
                    "signatory_name": "Board Admin",
                    "signatory_email": "board@scholarship.test",
                    "signatory_phone": "08000000000",
                    "document": SimpleUploadedFile(
                        "registration.pdf",
                        b"%PDF-1.4\nregistration",
                        content_type="application/pdf",
                    ),
                },
            )
            organization.refresh_from_db()
            self.assertEqual(response.status_code, 302)
            self.assertEqual(organization.kyb_status, "SUBMITTED")
            self.assertTrue(OrganizationKyb.objects.filter(organization=organization).exists())
            self.assertTrue(PortalConfig.objects.filter(organization=organization).exists())

            self.client.force_login(platform_admin)
            response = self.client.post(
                "/platform/kyb/",
                {"organization": str(organization.id), "decision": "VERIFIED", "note": ""},
            )
            organization.refresh_from_db()
            self.assertEqual(response.status_code, 302)
            self.assertEqual(organization.kyb_status, "VERIFIED")
            self.assertEqual(organization.treasury_wallet.status, "TRUSTLINE_READY")


class OrganizationAuthorizationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="org-a@example.test",
            password="secret",
            full_name="Org A",
            role="ORG_ADMIN",
        )
        self.other_admin = User.objects.create_user(
            email="org-b@example.test",
            password="secret",
            full_name="Org B",
            role="ORG_ADMIN",
        )
        self.organization = Organization.objects.create(
            name="Org A",
            slug="org-a",
            type="SCHOLARSHIP_BOARD",
            admin=self.admin,
        )
        other_organization = Organization.objects.create(
            name="Org B",
            slug="org-b",
            type="SCHOLARSHIP_BOARD",
            admin=self.other_admin,
        )
        self.applicant = User.objects.create_user(
            email="applicant@example.test",
            password="secret",
            full_name="Applicant",
            role="BENEFICIARY",
        )
        self.profile = BeneficiaryProfile.objects.create(
            user=self.applicant,
            organization=other_organization,
            legal_name="Applicant",
        )

    def test_org_admin_cannot_change_another_organizations_application(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            "/org/applications/",
            {"profile": str(self.profile.id), "decision": "APPROVED", "note": ""},
        )

        self.assertEqual(response.status_code, 404)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.status, "APPLIED")

    def test_non_org_role_cannot_access_organization_dashboard(self):
        self.client.force_login(self.applicant)

        response = self.client.get("/org/")

        self.assertEqual(response.status_code, 404)

    def test_org_admin_cannot_read_another_organizations_schedule(self):
        schedule = Schedule.objects.create(
            organization=self.profile.organization,
            denomination="FIXED_USDT",
            amount_per_tranche=100,
            frequency="ONE_TIME",
            start_at=timezone.now(),
            created_by=self.other_admin,
        )
        self.client.force_login(self.admin)

        response = self.client.get(f"/org/schedules/{schedule.id}/")

        self.assertEqual(response.status_code, 404)

    def test_application_decision_notifies_the_applicant(self):
        applicant = User.objects.create_user(
            email="own-applicant@example.test",
            password="secret",
            full_name="Own Applicant",
            role="BENEFICIARY",
        )
        profile = BeneficiaryProfile.objects.create(
            user=applicant,
            organization=self.organization,
            legal_name=applicant.full_name,
        )
        self.client.force_login(self.admin)

        response = self.client.post(
            "/org/applications/",
            {"profile": str(profile.id), "decision": "APPROVED", "note": ""},
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(NotificationLog.objects.filter(user=applicant, channel="EMAIL").exists())
