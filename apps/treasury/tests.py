import json
from decimal import ROUND_DOWN, Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.accounts.models import User
from apps.integrations.providers import get_deposit_provider
from apps.organizations.models import Organization
from apps.stellar_gateway.base import StellarGatewayError
from apps.treasury.models import Conversion, Deposit, LedgerEntry, StellarTx
from apps.treasury.services import handle_deposit_webhook, retry_pending_deposits
from apps.wallets.models import Wallet


@override_settings(WEBHOOK_SECRET="test-webhook-secret")
class DepositWebhookTests(TestCase):
    def setUp(self):
        admin = User.objects.create_user(
            email="treasury@example.test",
            password="secret",
            full_name="Treasury Admin",
            role="ORG_ADMIN",
        )
        wallet = Wallet.objects.create(
            owner_type="ORG_TREASURY",
            public_key="G" + "A" * 55,
            status="TRUSTLINE_READY",
        )
        self.organization = Organization.objects.create(
            name="Deposit Board",
            slug="deposit-board",
            type="SCHOLARSHIP_BOARD",
            admin=admin,
            treasury_wallet=wallet,
        )

    def make_payload(self, reference="MOCK-UNIQUE-1", amount="1000000.00"):
        payload = json.dumps(
            {
                "organization_id": str(self.organization.id),
                "amount_ngn": amount,
                "reference": reference,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return payload

    def test_signed_webhook_converts_once_and_duplicate_is_idempotent(self):
        provider = get_deposit_provider()
        payload = self.make_payload()
        signature = provider.sign_webhook(payload)

        first = handle_deposit_webhook(payload, signature)
        duplicate = handle_deposit_webhook(payload, signature)

        self.assertEqual(first.id, duplicate.id)
        self.assertEqual(Deposit.objects.count(), 1)
        self.assertEqual(Conversion.objects.count(), 1)
        self.assertEqual(LedgerEntry.objects.count(), 2)
        self.assertEqual(first.status, "CONVERTED")
        conversion = Conversion.objects.get()
        expected_usdt = (Decimal("1000000.00") / conversion.quote.rate_ngn_per_usdt).quantize(
            Decimal("0.0000001"),
            rounding=ROUND_DOWN,
        )
        self.assertEqual(conversion.amount_out, expected_usdt)

    def test_invalid_signature_is_rejected_without_writing(self):
        with self.assertRaisesMessage(ValueError, "Invalid deposit webhook signature."):
            handle_deposit_webhook(self.make_payload(), "bad-signature")

        self.assertFalse(Deposit.objects.exists())

    @patch("apps.treasury.services.get_gateway")
    def test_failed_mint_keeps_deposit_pending_and_can_resume(self, get_gateway):
        provider = get_deposit_provider()
        payload = self.make_payload(reference="MOCK-RETRY")
        signature = provider.sign_webhook(payload)
        gateway = get_gateway.return_value
        gateway.mint_usdt.side_effect = [
            StellarGatewayError("Horizon unavailable."),
            StellarTx.objects.create(
                purpose="MINT_DEPOSIT",
                hash="a" * 64,
                idempotency_key="deposit:MOCK-RETRY",
                status="SUCCESS",
            ),
        ]

        with self.assertRaisesMessage(StellarGatewayError, "Horizon unavailable."):
            handle_deposit_webhook(payload, signature)

        deposit = Deposit.objects.get(reference="MOCK-RETRY")
        conversion = Conversion.objects.get(deposit=deposit)
        self.assertEqual(deposit.status, "PENDING")
        self.assertIsNone(conversion.stellar_tx_id)
        self.assertFalse(LedgerEntry.objects.exists())

        retry_pending_deposits()
        result = Deposit.objects.get(reference="MOCK-RETRY")

        self.assertEqual(result.status, "CONVERTED")
        self.assertEqual(Conversion.objects.get(deposit=deposit).stellar_tx.hash, "a" * 64)
        self.assertEqual(LedgerEntry.objects.count(), 2)
