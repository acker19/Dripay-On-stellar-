from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from apps.accounts.models import User
from apps.organizations.models import Organization
from apps.stellar_gateway.base import StellarGatewayError
from apps.wallets.key_vault import LocalFernetVault
from apps.wallets.models import Wallet
from apps.wallets.services import provision_organization_wallet, retry_wallet_setup


class KeyVaultTests(SimpleTestCase):
    @override_settings(KEYVAULT_FERNET_KEY="", DEBUG=True, SECRET_KEY="test-key")
    def test_wallet_secrets_are_encrypted_and_round_trip(self):
        vault = LocalFernetVault()
        secret = "S" + "A" * 55

        ciphertext = vault.encrypt(secret)

        self.assertNotEqual(ciphertext, secret)
        self.assertEqual(vault.decrypt(ciphertext), secret)


class WalletRetryTests(TestCase):
    @patch("apps.wallets.services.get_gateway")
    def test_failed_trustline_setup_is_persisted_for_retry(self, get_gateway):
        wallet = Wallet.objects.create(
            owner_type="BENEFICIARY",
            public_key="G" + "A" * 55,
            secret_ciphertext="encrypted-secret",
        )
        get_gateway.return_value.ensure_trustline.side_effect = StellarGatewayError("Horizon unavailable.")

        result = retry_wallet_setup(wallet)

        wallet.refresh_from_db()
        self.assertEqual(result.status, "FAILED")
        self.assertEqual(wallet.status, "FAILED")
        self.assertEqual(wallet.last_error, "Horizon unavailable.")

    @patch("apps.wallets.services.provision_wallet")
    def test_provisioned_treasury_is_set_on_original_organization(self, provision_wallet):
        admin = User.objects.create_user(email="org@example.com", password="test-pass")
        organization = Organization.objects.create(
            name="Example Scholarship Board",
            slug="example-scholarship-board",
            type="SCHOLARSHIP_BOARD",
            admin=admin,
        )
        wallet = Wallet.objects.create(owner_type="ORG_TREASURY", public_key="G" + "A" * 55)
        provision_wallet.return_value = wallet

        result = provision_organization_wallet(organization)

        self.assertEqual(result, wallet)
        self.assertEqual(organization.treasury_wallet_id, wallet.id)
