from decimal import Decimal

from django.test import TestCase, override_settings

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.integrations.models import DemoSettings
from apps.integrations.providers import get_fx_provider, get_kyb_provider


@override_settings(DEMO_MODE=True, KYB_AUTO_APPROVE=False, FX_PROVIDER="mock", KYB_PROVIDER="mock")
class PlatformDemoToolsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="platform@example.test",
            password="secret",
            full_name="Platform Admin",
            role="PLATFORM_ADMIN",
        )
        self.client.force_login(self.admin)

    def test_fx_rate_override_is_applied_and_audited(self):
        response = self.client.post("/platform/demo/", {"action": "set_fx_rate", "rate": "1450.2500000"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(get_fx_provider().get_quote().rate_ngn_per_usdt, Decimal("1450.2500000"))
        self.assertTrue(AuditLog.objects.filter(actor=self.admin, action="DEMO_FX_RATE_UPDATED").exists())

    def test_kyb_override_can_be_toggled_and_is_audited(self):
        response = self.client.post("/platform/demo/", {"action": "toggle_kyb"})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(DemoSettings.objects.get().kyb_auto_approve_override)
        self.assertEqual(get_kyb_provider().check(None), "VERIFIED")
        self.assertTrue(AuditLog.objects.filter(actor=self.admin, action="DEMO_KYB_OVERRIDE_UPDATED").exists())

    def test_platform_health_reports_simulated_gateway_status(self):
        response = self.client.get("/platform/health/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Horizon: Simulated (no network call)")
        self.assertContains(response, "Friendbot: Simulated (no network call)")
