import hashlib
from abc import ABC, abstractmethod


def lock_batch_idempotency_key(tranches):
    keys = sorted(tranche.idempotency_key for tranche in tranches)
    return "lock:" + hashlib.sha256("|".join(keys).encode()).hexdigest()


class StellarGatewayError(Exception):
    """A recoverable error returned by a Stellar gateway operation."""


class StellarGateway(ABC):
    @abstractmethod
    def create_funded_wallet(self): ...
    @abstractmethod
    def ensure_trustline(self, wallet): ...
    @abstractmethod
    def mint_usdt(self, to_wallet, amount, idempotency_key=None): ...
    @abstractmethod
    def lock_tranches(self, treasury_wallet, tranches, grace_s): ...
    @abstractmethod
    def has_successful_lock(self, tranches): ...
    @abstractmethod
    def claim_and_convert(
        self,
        beneficiary_wallet,
        tranche,
        usdt_to_platform,
        usdt_excess_to_org,
        idempotency_key=None,
    ): ...
    @abstractmethod
    def clawback(self, treasury_wallet, tranches): ...
    @abstractmethod
    def early_release_demo(self, treasury_wallet, tranche, new_unlock_ts, grace_s): ...
    @abstractmethod
    def reclaim_stale(self, treasury_wallet, tranche): ...
    @abstractmethod
    def get_balances(self, public_key): ...
    @abstractmethod
    def verify_balance(self, balance_id, expected): ...
    @abstractmethod
    def explorer_tx_url(self, tx_hash): ...
    @abstractmethod
    def health_check(self): ...
