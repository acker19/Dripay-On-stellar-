import hashlib
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import NamedTuple

import requests
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connection, transaction
from stellar_sdk import (
    Asset,
    Claimant,
    ClaimPredicate,
    FeeBumpTransactionEnvelope,
    Keypair,
    Network,
    Server,
    TransactionBuilder,
)
from stellar_sdk.exceptions import BaseHorizonError, NotFoundError
from stellar_sdk.memo import HashMemo

from apps.core.money import to_stellar_amount
from apps.stellar_gateway.base import StellarGatewayError, lock_batch_idempotency_key
from apps.treasury.models import StellarTx
from apps.wallets.key_vault import LocalFernetVault


class _SubmissionFailure(NamedTuple):
    error: StellarGatewayError


class HorizonGateway:
    def __init__(self):
        if settings.STELLAR_NETWORK != "testnet":
            raise ImproperlyConfigured("Dripay supports Stellar testnet only.")
        if not settings.ISSUER_PUBLIC or not settings.FEE_SOURCE_SECRET:
            raise ImproperlyConfigured("ISSUER_PUBLIC and FEE_SOURCE_SECRET must be configured.")
        self.server = Server(settings.HORIZON_URL)
        self.network_passphrase = Network.TESTNET_NETWORK_PASSPHRASE
        self.issuer_public = settings.ISSUER_PUBLIC
        self.asset = Asset(settings.ASSET_CODE, self.issuer_public)
        self.fee_source = Keypair.from_secret(settings.FEE_SOURCE_SECRET)
        self.vault = LocalFernetVault()

    @staticmethod
    def build_claimants(beneficiary_pk, org_pk, unlock_ts, grace_s):
        if unlock_ts <= int(time.time()):
            raise ValueError("A claimable balance unlock time must be in the future.")
        beneficiary_predicate = ClaimPredicate.predicate_not(ClaimPredicate.predicate_before_absolute_time(unlock_ts))
        org_predicate = ClaimPredicate.predicate_or(
            ClaimPredicate.predicate_before_absolute_time(unlock_ts),
            ClaimPredicate.predicate_not(ClaimPredicate.predicate_before_absolute_time(unlock_ts + grace_s)),
        )
        return [
            Claimant(beneficiary_pk, beneficiary_predicate),
            Claimant(org_pk, org_predicate),
        ]

    def _wallet_keypair(self, wallet):
        if not wallet.secret_ciphertext:
            raise ImproperlyConfigured(f"Wallet {wallet.id} has no encrypted signing key.")
        return Keypair.from_secret(self.vault.decrypt(wallet.secret_ciphertext))

    @staticmethod
    def _key_lock_id(public_key):
        digest = hashlib.sha256(public_key.encode()).digest()[:8]
        return int.from_bytes(digest, "big", signed=True)

    def _lock_account(self, public_key):
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [self._key_lock_id(public_key)])

    def _lookup_transaction(self, tx_hash):
        try:
            return self.server.transactions().transaction(tx_hash).call()
        except NotFoundError:
            return None
        except (BaseHorizonError, requests.RequestException) as exc:
            raise StellarGatewayError("Horizon could not confirm the transaction status.") from exc

    @staticmethod
    def _record_success(tx):
        tx.status = "SUCCESS"
        tx.submitted_at = datetime.now(UTC)
        tx.save(update_fields=["status", "submitted_at", "updated_at"])
        return tx

    @classmethod
    def _record_lookup_result(cls, tx, result):
        if result.get("successful", True):
            return cls._record_success(tx)
        tx.status = "FAILED"
        tx.result_code = "tx_failed"
        tx.save(update_fields=["status", "result_code", "updated_at"])
        return _SubmissionFailure(StellarGatewayError("Horizon reports that the Stellar transaction failed."))

    @staticmethod
    def _archive_attempt(tx, idempotency_key, status):
        tx.status = status
        tx.idempotency_key = f"{idempotency_key[:120]}:archived:{tx.hash}"
        tx.save(update_fields=["status", "idempotency_key", "updated_at"])

    def _submit_saved(self, tx, envelope, idempotency_key, retry_seq):
        try:
            accepted = self._lookup_transaction(tx.hash)
        except StellarGatewayError as exc:
            return _SubmissionFailure(exc)
        if accepted:
            return self._record_lookup_result(tx, accepted)
        if (datetime.now(UTC) - tx.created_at).total_seconds() >= 180:
            self._archive_attempt(tx, idempotency_key, "EXPIRED")
            return None
        try:
            self.server.submit_transaction(envelope)
        except BaseHorizonError as exc:
            extras = getattr(exc, "extras", None) or {}
            result_code = str(extras.get("result_codes", {}).get("transaction", ""))
            if result_code == "tx_bad_seq" and not retry_seq:
                self._archive_attempt(tx, idempotency_key, "FAILED")
                return "RETRY_SEQUENCE"
            try:
                accepted = self._lookup_transaction(tx.hash)
            except StellarGatewayError as lookup_error:
                return _SubmissionFailure(lookup_error)
            if accepted:
                return self._record_lookup_result(tx, accepted)
            tx.status = "FAILED"
            tx.result_code = result_code
            tx.save(update_fields=["status", "result_code", "updated_at"])
            return _SubmissionFailure(StellarGatewayError("The Stellar network rejected the transaction."))
        except requests.RequestException:
            return _SubmissionFailure(
                StellarGatewayError(
                    "Stellar did not confirm the transaction. The saved signed transaction is available for retry."
                )
            )
        return self._record_success(tx)

    def _submit(self, owner, purpose, operations, idempotency_key, retry_seq=False):
        result = self._submit_atomic(owner, purpose, operations, idempotency_key, retry_seq)
        if isinstance(result, _SubmissionFailure):
            raise result.error
        return result

    @transaction.atomic
    def _submit_atomic(self, owner, purpose, operations, idempotency_key, retry_seq=False):
        self._lock_account(owner.public_key)
        existing = StellarTx.objects.select_for_update().filter(idempotency_key=idempotency_key).first()
        if existing:
            if existing.status == "SUCCESS":
                return existing
            if existing.status == "FAILED":
                return _SubmissionFailure(StellarGatewayError("The Stellar transaction previously failed."))
            if existing.status == "PREPARED":
                saved_envelope = FeeBumpTransactionEnvelope.from_xdr(
                    existing.envelope_xdr,
                    self.network_passphrase,
                )
                result = self._submit_saved(existing, saved_envelope, idempotency_key, retry_seq)
                if result == "RETRY_SEQUENCE":
                    return self._submit_atomic(
                        owner,
                        purpose,
                        operations,
                        idempotency_key,
                        retry_seq=True,
                    )
                if result:
                    return result
        memo_digest = hashlib.sha256(idempotency_key.encode()).digest()
        account = self.server.load_account(owner.public_key)
        inner = TransactionBuilder(
            source_account=account,
            network_passphrase=self.network_passphrase,
            base_fee=100,
        ).add_memo(HashMemo(memo_digest))
        for operation in operations:
            inner.append_operation(operation)
        inner_envelope = inner.set_timeout(180).build()
        inner_envelope.sign(owner)
        fee_bump = TransactionBuilder.build_fee_bump_transaction(
            fee_source=self.fee_source.public_key,
            base_fee=200,
            inner_transaction_envelope=inner_envelope,
            network_passphrase=self.network_passphrase,
        )
        fee_bump.sign(self.fee_source)
        tx_hash = fee_bump.hash_hex()
        tx = StellarTx.objects.create(
            hash=tx_hash,
            idempotency_key=idempotency_key,
            purpose=purpose,
            envelope_xdr=fee_bump.to_xdr(),
            status="PREPARED",
        )
        try:
            self.server.submit_transaction(fee_bump)
        except BaseHorizonError as exc:
            extras = getattr(exc, "extras", None) or {}
            result_code = str(extras.get("result_codes", {}).get("transaction", ""))
            if result_code == "tx_bad_seq" and not retry_seq:
                self._archive_attempt(tx, idempotency_key, "FAILED")
                return self._submit_atomic(
                    owner,
                    purpose,
                    operations,
                    idempotency_key,
                    retry_seq=True,
                )
            try:
                accepted = self._lookup_transaction(tx_hash)
            except StellarGatewayError as lookup_error:
                return _SubmissionFailure(lookup_error)
            if accepted:
                return self._record_lookup_result(tx, accepted)
            tx.status = "FAILED"
            tx.result_code = result_code
            tx.save(update_fields=["status", "result_code", "updated_at"])
            return _SubmissionFailure(StellarGatewayError("The Stellar network rejected the transaction."))
        except requests.RequestException:
            try:
                accepted = self._lookup_transaction(tx_hash)
            except StellarGatewayError as lookup_error:
                return _SubmissionFailure(lookup_error)
            if accepted:
                return self._record_lookup_result(tx, accepted)
            if (datetime.now(UTC) - tx.created_at).total_seconds() >= 180:
                self._archive_attempt(tx, idempotency_key, "EXPIRED")
                return _SubmissionFailure(StellarGatewayError("The Stellar transaction expired before acceptance."))
            try:
                self.server.submit_transaction(fee_bump)
            except (BaseHorizonError, requests.RequestException):
                return _SubmissionFailure(
                    StellarGatewayError(
                        "Stellar did not confirm the transaction. The saved signed transaction can be retried."
                    )
                )
        return self._record_success(tx)

    def create_funded_wallet(self):
        keypair = Keypair.random()
        try:
            response = requests.get(
                settings.FRIENDBOT_URL,
                params={"addr": keypair.public_key},
                timeout=30,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise StellarGatewayError("Friendbot could not fund the new testnet wallet.") from exc
        return keypair.public_key, keypair.secret

    def ensure_trustline(self, wallet):
        from stellar_sdk import ChangeTrust

        owner = self._wallet_keypair(wallet)
        operation = ChangeTrust(asset=self.asset, source=owner.public_key)
        return self._submit(
            owner,
            "WALLET_SETUP",
            [operation],
            f"wallet-trustline:{wallet.id}",
        )

    def mint_usdt(self, to_wallet, amount, idempotency_key=None):
        issuer = Keypair.from_secret(settings.ISSUER_SECRET)
        from stellar_sdk import Payment

        operation = Payment(
            destination=to_wallet.public_key,
            asset=self.asset,
            amount=to_stellar_amount(Decimal(amount)),
            source=issuer.public_key,
        )
        return self._submit(
            issuer,
            "MINT_DEPOSIT",
            [operation],
            idempotency_key or f"mint:{to_wallet.id}:{to_stellar_amount(Decimal(amount))}",
        )

    def lock_tranches(self, treasury_wallet, tranches, grace_s):
        if not tranches or len(tranches) > 50:
            raise ValueError("A lock batch must contain between 1 and 50 tranches.")
        from stellar_sdk import CreateClaimableBalance

        batch_key = lock_batch_idempotency_key(tranches)
        tx = StellarTx.objects.filter(idempotency_key=batch_key, status="SUCCESS").first()
        if not tx:
            if any(tranche.balance_id for tranche in tranches):
                raise StellarGatewayError("A claimable balance needs manual review and will not be locked twice.")
            owner = self._wallet_keypair(treasury_wallet)
            operations = []
            for tranche in tranches:
                unlock_ts = int(tranche.unlock_at.timestamp())
                claimants = self.build_claimants(
                    tranche.profile.wallet.public_key,
                    treasury_wallet.public_key,
                    unlock_ts,
                    grace_s,
                )
                operations.append(
                    CreateClaimableBalance(
                        asset=self.asset,
                        amount=to_stellar_amount(Decimal(tranche.usdt_locked)),
                        claimants=claimants,
                        source=owner.public_key,
                    )
                )
            tx = self._submit(owner, "LOCK_BATCH", operations, batch_key)
        created = []
        for attempt in range(10):
            effects_request = self.server.effects().for_transaction(tx.hash).limit(200)
            records = []
            cursor = None
            while True:
                if cursor is not None:
                    effects_request.cursor(cursor)
                effects = effects_request.call()
                page_records = effects.get("_embedded", {}).get("records", [])
                records.extend(page_records)
                if not page_records or not effects.get("_links", {}).get("next", {}).get("href"):
                    break
                cursor = page_records[-1].get("paging_token")
                if cursor is None:
                    break
            created = [effect for effect in records if effect.get("type") == "claimable_balance_created"]
            if len(created) == len(tranches):
                break
            if attempt < 9:
                time.sleep(1)
        created = sorted(
            created,
            key=lambda effect: effect.get("paging_token", ""),
        )
        if len(created) != len(tranches):
            raise StellarGatewayError("Horizon did not return every created claimable balance.")
        balance_ids = {}
        for tranche, effect in zip(tranches, created):
            balance_id = effect.get("balance_id")
            if balance_id:
                balance_ids[str(tranche.id)] = balance_id
        return tx, balance_ids

    def has_successful_lock(self, tranches):
        return StellarTx.objects.filter(
            idempotency_key=lock_batch_idempotency_key(tranches),
            status="SUCCESS",
        ).exists()

    def claim_and_convert(
        self,
        beneficiary_wallet,
        tranche,
        usdt_to_platform,
        usdt_excess_to_org,
        idempotency_key=None,
    ):
        from stellar_sdk import ClaimClaimableBalance, Payment

        owner = self._wallet_keypair(beneficiary_wallet)
        operations = [
            ClaimClaimableBalance(
                balance_id=tranche.balance_id,
                source=owner.public_key,
            ),
            Payment(
                destination=settings.LIQUIDITY_PUBLIC,
                asset=self.asset,
                amount=to_stellar_amount(Decimal(usdt_to_platform)),
                source=owner.public_key,
            ),
        ]
        if Decimal(usdt_excess_to_org) > 0:
            operations.append(
                Payment(
                    destination=tranche.schedule.organization.treasury_wallet.public_key,
                    asset=self.asset,
                    amount=to_stellar_amount(Decimal(usdt_excess_to_org)),
                    source=owner.public_key,
                )
            )
        return self._submit(
            owner,
            "CLAIM_CONVERT",
            operations,
            idempotency_key or f"release:{tranche.idempotency_key}",
        )

    def clawback(self, treasury_wallet, tranches):
        from stellar_sdk import ClaimClaimableBalance

        if not tranches or len(tranches) > 50:
            raise ValueError("A clawback batch must contain between 1 and 50 tranches.")
        owner = self._wallet_keypair(treasury_wallet)
        operations = [
            ClaimClaimableBalance(balance_id=tranche.balance_id, source=owner.public_key) for tranche in tranches
        ]
        return self._submit(
            owner,
            "CLAWBACK",
            operations,
            "clawback:"
            + hashlib.sha256("|".join(sorted(tranche.idempotency_key for tranche in tranches)).encode()).hexdigest(),
        )

    def early_release_demo(self, treasury_wallet, tranche, new_unlock_ts, grace_s):
        from stellar_sdk import ClaimClaimableBalance, CreateClaimableBalance

        owner = self._wallet_keypair(treasury_wallet)
        claimants = self.build_claimants(
            tranche.profile.wallet.public_key,
            treasury_wallet.public_key,
            new_unlock_ts,
            grace_s,
        )
        operations = [
            ClaimClaimableBalance(balance_id=tranche.balance_id, source=owner.public_key),
            CreateClaimableBalance(
                asset=self.asset,
                amount=to_stellar_amount(Decimal(tranche.usdt_locked)),
                claimants=claimants,
                source=owner.public_key,
            ),
        ]
        tx = self._submit(
            owner, "EARLY_RELEASE_DEMO", operations, f"early-release:{tranche.idempotency_key}:{new_unlock_ts}"
        )
        effects = self.server.effects().for_transaction(tx.hash).call()
        records = effects.get("_embedded", {}).get("records", [])
        created = [effect for effect in records if effect.get("type") == "claimable_balance_created"]
        if len(created) != 1:
            raise StellarGatewayError("The new demo claimable balance could not be located.")
        return tx, created[0]["balance_id"]

    def reclaim_stale(self, treasury_wallet, tranche):
        return self.clawback(treasury_wallet, [tranche])

    def get_balances(self, public_key):
        account = self.server.accounts().account_id(public_key).call()
        balances = {"USDT": Decimal(0), "XLM": Decimal(0)}
        for item in account.get("balances", []):
            if item.get("asset_type") == "native":
                balances["XLM"] = Decimal(item["balance"])
            elif item.get("asset_code") == settings.ASSET_CODE and item.get("asset_issuer") == self.issuer_public:
                balances["USDT"] = Decimal(item["balance"])
        return balances

    def verify_balance(self, balance_id, expected):
        try:
            balance = self.server.claimable_balances().claimable_balance(balance_id).call()
        except NotFoundError:
            return False
        asset = balance.get("asset", "")
        if asset != f"{settings.ASSET_CODE}:{self.issuer_public}":
            return False
        if Decimal(balance.get("amount", "0")) != Decimal(expected["amount"]):
            return False
        unlock_ts = int(expected["unlock_at"].timestamp())
        claimant_map = {entry.get("destination"): entry.get("predicate") for entry in balance.get("claimants", [])}
        beneficiary_predicate = self._normalize_predicate(claimant_map.get(expected["beneficiary"], {}))
        org_predicate = self._normalize_predicate(claimant_map.get(expected["organization"], {}))
        grace_s = expected.get(
            "grace_s",
            settings.RECLAIM_GRACE_MINUTES * 60 if settings.DEMO_MODE else settings.RECLAIM_GRACE_DAYS * 86400,
        )
        return (
            len(claimant_map) == 2
            and beneficiary_predicate == {"not": {"abs_before": unlock_ts}}
            and org_predicate
            == {
                "or": [
                    {"abs_before": unlock_ts},
                    {"not": {"abs_before": unlock_ts + grace_s}},
                ]
            }
        )

    @staticmethod
    def _normalize_predicate(predicate):
        if isinstance(predicate, dict):
            return {
                key: (
                    HorizonGateway._normalize_absolute_time(value)
                    if key == "abs_before"
                    else HorizonGateway._normalize_predicate(value)
                )
                for key, value in predicate.items()
                if key != "abs_before_epoch"
            }
        if isinstance(predicate, list):
            return [HorizonGateway._normalize_predicate(value) for value in predicate]
        return predicate

    @staticmethod
    def _normalize_absolute_time(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            parsed = datetime.fromisoformat(str(value))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return int(parsed.timestamp())

    def explorer_tx_url(self, tx_hash):
        return settings.EXPLORER_TX_URL.format(hash=tx_hash)

    def health_check(self):
        results = {}
        for name, url in (
            ("horizon", f"{settings.HORIZON_URL.rstrip('/')}/"),
            ("friendbot", settings.FRIENDBOT_URL),
        ):
            try:
                response = requests.get(url, timeout=5)
            except requests.RequestException:
                results[name] = "Unreachable"
            else:
                results[name] = (
                    f"Reachable (HTTP {response.status_code})"
                    if response.status_code < 500
                    else f"Unavailable (HTTP {response.status_code})"
                )
        return results
