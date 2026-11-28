import hashlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import uuid4

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from stellar_sdk import Asset, Keypair

from apps.stellar_gateway.base import StellarGatewayError
from apps.stellar_gateway.horizon_gateway import FeeBumpTransactionEnvelope, HorizonGateway
from apps.stellar_gateway.management.commands.bootstrap_stellar import (
    BOOTSTRAP_BALANCE_USDT,
    Command,
    _configured_keypair,
)
from apps.treasury.models import StellarTx


class HorizonGatewayTests(TestCase):
    @override_settings(
        HORIZON_URL="https://horizon-testnet.stellar.org",
        FRIENDBOT_URL="https://friendbot.stellar.org",
    )
    def test_health_check_reports_horizon_and_friendbot_reachability(self):
        gateway = HorizonGateway.__new__(HorizonGateway)
        responses = [Mock(status_code=200), Mock(status_code=400)]

        with patch("apps.stellar_gateway.horizon_gateway.requests.get", side_effect=responses) as get:
            results = gateway.health_check()

        self.assertEqual(results, {"horizon": "Reachable (HTTP 200)", "friendbot": "Reachable (HTTP 400)"})
        self.assertEqual(get.call_count, 2)

    @override_settings(
        ASSET_CODE="USDT",
        ISSUER_PUBLIC="G" + "I" * 55,
        DEMO_MODE=True,
        RECLAIM_GRACE_MINUTES=5,
    )
    def test_verifies_amount_claimants_and_demo_grace_predicates(self):
        unlock_at = timezone.now() + timedelta(days=1)
        unlock_ts = int(unlock_at.timestamp())
        unlock_horizon_time = datetime.fromtimestamp(unlock_ts, tz=UTC).isoformat().replace("+00:00", "Z")
        grace_horizon_time = datetime.fromtimestamp(unlock_ts + 300, tz=UTC).isoformat().replace("+00:00", "Z")
        gateway = HorizonGateway.__new__(HorizonGateway)
        gateway.issuer_public = "G" + "I" * 55
        gateway.server = Mock()
        gateway.server.claimable_balances.return_value.claimable_balance.return_value.call.return_value = {
            "asset": f"USDT:{gateway.issuer_public}",
            "amount": "25.0000000",
            "claimants": [
                {
                    "destination": "beneficiary",
                    "predicate": {"not": {"abs_before": unlock_horizon_time, "abs_before_epoch": str(unlock_ts)}},
                },
                {
                    "destination": "organization",
                    "predicate": {
                        "or": [
                            {"abs_before": unlock_horizon_time, "abs_before_epoch": str(unlock_ts)},
                            {
                                "not": {
                                    "abs_before": grace_horizon_time,
                                    "abs_before_epoch": str(unlock_ts + 300),
                                }
                            },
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

    def test_lock_tranches_retries_until_horizon_effects_are_indexed(self):
        gateway = HorizonGateway.__new__(HorizonGateway)
        gateway.asset = Asset("USDT", Keypair.random().public_key)
        gateway.server = Mock()
        owner = Keypair.random()
        organization_public_key = Keypair.random().public_key
        tx = Mock(hash="transaction-hash")
        first = Mock(
            id=uuid4(),
            idempotency_key="first",
            balance_id="",
            unlock_at=timezone.now() + timedelta(minutes=1),
            usdt_locked=Decimal(10),
            profile=Mock(wallet=Mock(public_key=Keypair.random().public_key)),
        )
        second = Mock(
            id=uuid4(),
            idempotency_key="second",
            balance_id="",
            unlock_at=timezone.now() + timedelta(minutes=2),
            usdt_locked=Decimal(10),
            profile=Mock(wallet=Mock(public_key=Keypair.random().public_key)),
        )
        request = gateway.server.effects.return_value.for_transaction.return_value
        request.limit.return_value = request
        request.cursor.return_value = request
        empty_response = {"_embedded": {"records": []}}
        first_page = {
            "_embedded": {
                "records": [
                    {"type": "claimable_balance_created", "balance_id": "balance-second", "paging_token": "2"},
                    {"type": "claimable_balance_claimant_created", "balance_id": "ignored", "paging_token": "3"},
                ]
            },
            "_links": {"next": {"href": "https://horizon.example/effects?cursor=3"}},
        }
        second_page = {
            "_embedded": {
                "records": [{"type": "claimable_balance_created", "balance_id": "balance-first", "paging_token": "1"}]
            }
        }
        request.call.side_effect = [
            empty_response,
            first_page,
            second_page,
        ]

        with (
            patch.object(gateway, "_wallet_keypair", return_value=owner),
            patch.object(gateway, "_submit", return_value=tx),
            patch("apps.stellar_gateway.horizon_gateway.time.sleep") as sleep,
        ):
            result_tx, balance_ids = gateway.lock_tranches(
                Mock(public_key=organization_public_key),
                [first, second],
                3600,
            )

        self.assertEqual(result_tx, tx)
        self.assertEqual(
            balance_ids,
            {str(first.id): "balance-first", str(second.id): "balance-second"},
        )
        request.limit.assert_called_with(200)
        request.cursor.assert_called_once_with("3")
        sleep.assert_called_once_with(1)

    def test_existing_successful_lock_is_recovered_after_unlock_time(self):
        idempotency_key = "expired-lock"
        batch_key = "lock:" + hashlib.sha256(idempotency_key.encode()).hexdigest()
        tx = StellarTx.objects.create(
            purpose="LOCK_BATCH",
            hash="c" * 64,
            idempotency_key=batch_key,
            status="SUCCESS",
        )
        request = Mock()
        request.limit.return_value = request
        request.call.return_value = {
            "_embedded": {
                "records": [
                    {"type": "claimable_balance_created", "balance_id": "recovered-balance", "paging_token": "1"}
                ]
            }
        }
        gateway = HorizonGateway.__new__(HorizonGateway)
        gateway.server = Mock()
        gateway.server.effects.return_value.for_transaction.return_value = request
        tranche = Mock(id=uuid4(), idempotency_key=idempotency_key)
        treasury_wallet = Mock()

        with (
            patch.object(gateway, "_wallet_keypair") as wallet_keypair,
            patch.object(gateway, "_submit") as submit,
        ):
            result_tx, balance_ids = gateway.lock_tranches(treasury_wallet, [tranche], 3600)

        self.assertEqual(result_tx, tx)
        self.assertEqual(balance_ids, {str(tranche.id): "recovered-balance"})
        wallet_keypair.assert_not_called()
        submit.assert_not_called()


class BootstrapStellarTests(SimpleTestCase):
    def test_existing_funded_accounts_with_seed_balance_are_noop(self):
        command = Command()
        gateway = Mock()
        issuer = Keypair.random()
        liquidity = Keypair.random()
        gateway.server.accounts.return_value.account_id.return_value.call.return_value = {
            "sequence": "10",
            "balances": [
                {"asset_type": "native", "balance": "10000.0000000"},
                {
                    "asset_code": "USDT",
                    "asset_issuer": "G" + "I" * 55,
                    "balance": str(BOOTSTRAP_BALANCE_USDT),
                },
            ],
        }
        gateway.issuer_public = "G" + "I" * 55

        with override_settings(ASSET_CODE="USDT"):
            command._ensure_funded(gateway.server, liquidity, "LIQUIDITY")
            command._ensure_trustline(gateway, liquidity, "LIQUIDITY")
            command._seed_liquidity(gateway, issuer, liquidity)

        gateway._submit.assert_not_called()

    def test_secret_only_configuration_derives_public_key(self):
        keypair = Keypair.random()

        configured, generated = _configured_keypair("ISSUER", "", keypair.secret)

        self.assertEqual(configured.public_key, keypair.public_key)
        self.assertFalse(generated)

    @override_settings(FRIENDBOT_URL="https://friendbot.example/")
    def test_unfunded_account_is_funded_by_friendbot(self):
        command = Command()
        keypair = Keypair.random()
        server = Mock()
        response = Mock()
        funded_account = {"balances": [{"asset_type": "native", "balance": "10000.0000000"}]}

        with (
            patch.object(command, "_account", side_effect=[None, funded_account]),
            patch(
                "apps.stellar_gateway.management.commands.bootstrap_stellar.requests.get",
                return_value=response,
            ) as get,
        ):
            command._ensure_funded(server, keypair, "ISSUER")

        get.assert_called_once_with(
            "https://friendbot.example/",
            params={"addr": keypair.public_key},
            timeout=30,
        )
        response.raise_for_status.assert_called_once_with()
