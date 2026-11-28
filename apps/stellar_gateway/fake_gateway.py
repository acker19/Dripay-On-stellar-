import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from django.conf import settings

from apps.stellar_gateway.base import StellarGatewayError, lock_batch_idempotency_key
from apps.treasury.models import StellarTx


class FakeGateway:
    def __init__(self):
        self.next_hash = 1

    def _tx(self, purpose, idempotency_key=None):
        if idempotency_key:
            existing = StellarTx.objects.filter(idempotency_key=idempotency_key).first()
            if existing:
                return existing
        h = hashlib.sha256(f"{purpose}:{uuid.uuid4()}".encode()).hexdigest()
        self.next_hash += 1
        tx = StellarTx.objects.create(
            purpose=purpose,
            hash=h,
            idempotency_key=idempotency_key,
            status="SUCCESS",
        )
        return tx

    def create_funded_wallet(self):
        from stellar_sdk import Keypair

        keypair = Keypair.random()
        return keypair.public_key, keypair.secret

    def ensure_trustline(self, wallet):
        wallet.status = "TRUSTLINE_READY"
        wallet.save(update_fields=["status", "updated_at"])
        return self._tx("WALLET_SETUP", f"wallet-trustline:{wallet.id}")

    def mint_usdt(self, to_wallet, amount, idempotency_key=None):
        return self._tx(
            "MINT_DEPOSIT",
            idempotency_key or f"mint:{to_wallet.id}:{amount}",
        )

    def lock_tranches(self, treasury_wallet, tranches, grace_s):
        batch_key = lock_batch_idempotency_key(tranches)
        existing = StellarTx.objects.filter(idempotency_key=batch_key, status="SUCCESS").exists()
        if not existing and any(tranche.balance_id for tranche in tranches):
            raise StellarGatewayError("A claimable balance needs manual review and will not be locked twice.")
        tx = self._tx(
            "LOCK_BATCH",
            batch_key,
        )
        balances = {}
        for t in tranches:
            balances[str(t.id)] = f"cb-{tx.hash}-{t.index}"
        return tx, balances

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
        unlock = tranche.unlock_at
        if unlock.tzinfo is None:
            unlock = unlock.replace(tzinfo=UTC)
        if datetime.now(UTC) < unlock:
            raise ValueError("Claimable balance cannot be claimed before unlock")
        return self._tx("CLAIM_CONVERT", idempotency_key or f"release:{tranche.idempotency_key}")

    def clawback(self, treasury_wallet, tranches):
        now = datetime.now(UTC)
        if any(now >= t.unlock_at.replace(tzinfo=t.unlock_at.tzinfo or UTC) for t in tranches):
            raise ValueError("A tranche can only be clawed back before unlock")
        return self._tx(
            "CLAWBACK",
            "clawback:"
            + hashlib.sha256("|".join(sorted(tranche.idempotency_key for tranche in tranches)).encode()).hexdigest(),
        )

    def early_release_demo(self, treasury_wallet, tranche, new_unlock_ts, grace_s):
        tx = self._tx(
            "EARLY_RELEASE_DEMO",
            f"early-release:{tranche.idempotency_key}:{new_unlock_ts}",
        )
        return tx, f"cb-{tx.hash}-{tranche.index}"

    def reclaim_stale(self, treasury_wallet, tranche):
        grace = (
            timedelta(minutes=settings.RECLAIM_GRACE_MINUTES)
            if settings.DEMO_MODE
            else timedelta(days=settings.RECLAIM_GRACE_DAYS)
        )
        if datetime.now(UTC) < tranche.unlock_at.replace(tzinfo=tranche.unlock_at.tzinfo or UTC) + grace:
            raise ValueError("A tranche cannot be reclaimed before its grace period")
        return self._tx("RECLAIM", f"reclaim:{tranche.idempotency_key}")

    def get_balances(self, public_key):
        return {"USDT": Decimal(0), "XLM": Decimal(10000)}

    def verify_balance(self, balance_id, expected):
        return bool(balance_id)

    def explorer_tx_url(self, tx_hash):
        from django.conf import settings

        return settings.EXPLORER_TX_URL.format(hash=tx_hash)

    def health_check(self):
        return {"horizon": "Simulated (no network call)", "friendbot": "Simulated (no network call)"}
