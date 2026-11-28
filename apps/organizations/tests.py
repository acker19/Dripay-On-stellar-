
from django.test import TestCase

from apps.organizations.models import Organization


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
