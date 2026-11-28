from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.organizations.models import Organization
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


def provision_wallet(owner_type):
    public_key, secret = get_gateway().create_funded_wallet()
    wallet = Wallet(owner_type=owner_type, public_key=public_key, status="PENDING")
    wallet.set_secret(secret)
    wallet.save()
    return _ensure_trustline(wallet)


def provision_organization_wallet(organization):
    wallet = organization.treasury_wallet
    if wallet and wallet.status == "TRUSTLINE_READY":
        return wallet
    if wallet:
        return _ensure_trustline(wallet)
    wallet = provision_wallet("ORG_TREASURY")
    with transaction.atomic():
        locked_organization = Organization.objects.select_for_update().get(id=organization.id)
        if locked_organization.treasury_wallet_id:
            wallet = locked_organization.treasury_wallet
        else:
            locked_organization.treasury_wallet = wallet
            locked_organization.save(update_fields=["treasury_wallet", "updated_at"])
        organization.treasury_wallet = wallet
    return wallet


def retry_wallet_setup(wallet):
    with transaction.atomic():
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
