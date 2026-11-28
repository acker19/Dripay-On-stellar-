
from datetime import timedelta
from unittest.mock import Mock, patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.stellar_gateway.base import StellarGatewayError
from apps.stellar_gateway.horizon_gateway import FeeBumpTransactionEnvelope, HorizonGateway
from apps.treasury.models import StellarTx


class HorizonGatewayTests(TestCase):
    @override_settings(
        ASSET_CODE="USDT",
        ISSUER_PUBLIC="G" + "I" * 55,
        DEMO_MODE=True,
        RECLAIM_GRACE_MINUTES=5,
    )
    def test_verifies_amount_claimants_and_demo_grace_predicates(self):
        unlock_at = timezone.now() + timedelta(days=1)
        unlock_ts = int(unlock_at.timestamp())
        gateway = HorizonGateway.__new__(HorizonGateway)
        gateway.issuer_public = "G" + "I" * 55
        gateway.server = Mock()
        gateway.server.claimable_balances.return_value.claimable_balance.return_value.call.return_value = {
            "asset": f"USDT:{gateway.issuer_public}",
            "amount": "25.0000000",
            "claimants": [
                {"destination": "beneficiary", "predicate": {"not": {"abs_before": str(unlock_ts)}}},
                {
                    "destination": "organization",
                    "predicate": {
                        "or": [
                            {"abs_before": str(unlock_ts)},
                            {"not": {"abs_before": str(unlock_ts + 300)}},
                        ]
                    },
                },
            ],
        }

        self.assertTrue(
            gateway.verify_balance(
                "balance-id",
                {
                    "amount": "25",
                    "beneficiary": "beneficiary",
                    "organization": "organization",
                    "unlock_at": unlock_at,
                    "grace_s": 300,
                },
            )
        )

    def test_prepared_transaction_reuses_saved_signed_xdr(self):
        tx = StellarTx.objects.create(
            purpose="WALLET_SETUP",
            hash="a" * 64,
            idempotency_key="wallet-trustline:test",
            envelope_xdr="saved-signed-xdr",
            status="PREPARED",
        )
        owner = Mock(public_key="G" + "A" * 55)
        gateway = HorizonGateway.__new__(HorizonGateway)
        gateway.network_passphrase = "test-passphrase"
        gateway.server = Mock()
        saved_envelope = Mock()

        with (
            patch.object(FeeBumpTransactionEnvelope, "from_xdr", return_value=saved_envelope) as from_xdr,
            patch.object(gateway, "_submit_saved", return_value=tx) as submit_saved,
        ):
            result = gateway._submit(owner, "WALLET_SETUP", [], tx.idempotency_key)

        self.assertEqual(result, tx)
        from_xdr.assert_called_once_with("saved-signed-xdr", "test-passphrase")
        submit_saved.assert_called_once_with(tx, saved_envelope, tx.idempotency_key, False)

    def test_ambiguous_retry_keeps_prepared_transaction_for_recovery(self):
        tx = StellarTx.objects.create(
            purpose="WALLET_SETUP",
            hash="b" * 64,
            idempotency_key="wallet-trustline:ambiguous",
            envelope_xdr="signed-xdr-to-retry",
            status="PREPARED",
        )
        gateway = HorizonGateway.__new__(HorizonGateway)
        gateway.network_passphrase = "test-passphrase"
        owner = Mock(public_key="G" + "B" * 55)

        with (
            patch.object(FeeBumpTransactionEnvelope, "from_xdr", return_value=Mock()),
            patch.object(
                gateway,
                "_lookup_transaction",
                side_effect=StellarGatewayError("Horizon unavailable."),
            ),
            self.assertRaisesMessage(StellarGatewayError, "Horizon unavailable."),
        ):
            gateway._submit(owner, "WALLET_SETUP", [], tx.idempotency_key)

        tx.refresh_from_db()
        self.assertEqual(tx.status, "PREPARED")
        self.assertEqual(tx.envelope_xdr, "signed-xdr-to-retry")
