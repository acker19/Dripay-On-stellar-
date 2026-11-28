from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.stellar_gateway.base import StellarGatewayError
from apps.stellar_gateway.factory import get_gateway
from apps.wallets.models import Wallet


def _ensure_trustline(wallet):
    try:
        get_gateway().ensure_trustline(wallet)
    except StellarGatewayError as exc:
        wallet.status = "FAILED"
        wallet.last_error = str(exc)
        wallet.save(update_fields=["status", "last_error", "updated_at"])
        return wallet
    wallet.status = "TRUSTLINE_READY"
    wallet.last_error = ""
    wallet.save(update_fields=["status", "last_error", "updated_at"])
    return wallet


@transaction.atomic
def provision_wallet(owner_type):
    public_key, secret = get_gateway().create_funded_wallet()
    wallet = Wallet(owner_type=owner_type, public_key=public_key, status="PENDING")
    wallet.set_secret(secret)
    wallet.save()
    return _ensure_trustline(wallet)


@transaction.atomic
def provision_organization_wallet(organization):
    wallet = organization.treasury_wallet
    if wallet and wallet.status == "TRUSTLINE_READY":
        return wallet
    if wallet:
        return _ensure_trustline(wallet)
    wallet = provision_wallet("ORG_TREASURY")
    organization.treasury_wallet = wallet
    organization.save(update_fields=["treasury_wallet", "updated_at"])
    return wallet


@transaction.atomic
def retry_wallet_setup(wallet):
    wallet = Wallet.objects.select_for_update().get(id=wallet.id)
    if wallet.status == "TRUSTLINE_READY":
        return wallet
    if not wallet.secret_ciphertext:
        raise ValueError("This wallet has no encrypted signing key and cannot be retried.")
    return _ensure_trustline(wallet)


def retry_pending_wallets():
    pending = Wallet.objects.filter(
        status__in=["PENDING", "FAILED"],
        secret_ciphertext__gt="",
        updated_at__lte=timezone.now() - timedelta(seconds=settings.KEEPER_INTERVAL_SECONDS),
    )
    for wallet in pending.iterator():
        retry_wallet_setup(wallet)
