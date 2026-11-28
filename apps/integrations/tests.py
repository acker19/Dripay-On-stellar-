from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.integrations.providers import get_fx_provider, get_kyb_provider


class ProviderSelectionTests(TestCase):
    @override_settings(FX_PROVIDER="mock", KYB_PROVIDER="mock", KYB_AUTO_APPROVE=True)
    def test_mock_providers_are_selected_from_settings(self):
        self.assertEqual(get_fx_provider().__class__.__name__, "MockFxRateProvider")
        self.assertEqual(get_kyb_provider().check(None), "VERIFIED")

    @override_settings(FX_PROVIDER="live")
    def test_unimplemented_provider_fails_explicitly(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "Unsupported FX provider: live"):
            get_fx_provider()

    @override_settings(DEMO_MODE=True, MOCK_FX_BASE_NGN_PER_USDT="1600")
    def test_mock_fx_wobble_is_bounded_and_stable_in_each_minute_bucket(self):
        fixed_time = timezone.now().replace(second=0, microsecond=0)
        with patch("apps.integrations.providers.timezone.now", return_value=fixed_time):
            first = get_fx_provider().get_quote()
            second = get_fx_provider().get_quote()

        self.assertEqual(first.rate_ngn_per_usdt, second.rate_ngn_per_usdt)
        self.assertLessEqual(abs(first.rate_ngn_per_usdt - Decimal(1600)), Decimal(8))
