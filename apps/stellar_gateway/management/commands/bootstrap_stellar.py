import time
from decimal import Decimal

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from stellar_sdk import Asset, ChangeTrust, Keypair, Network, Payment, Server
from stellar_sdk.exceptions import BaseHorizonError, NotFoundError

from apps.core.money import to_stellar_amount
from apps.stellar_gateway.horizon_gateway import HorizonGateway
from apps.treasury.models import StellarTx

BOOTSTRAP_BALANCE_USDT = Decimal(1000000)
MIN_ACCOUNT_XLM = Decimal(100)


def _configured_keypair(name, public_value, secret_value):
    if secret_value:
        try:
            keypair = Keypair.from_secret(secret_value)
        except ValueError as exc:
            raise CommandError(f"{name}_SECRET is not a valid Stellar secret.") from exc
        if public_value and public_value != keypair.public_key:
            raise CommandError(f"{name}_PUBLIC does not match {name}_SECRET.")
        return keypair, False
    if public_value:
        raise CommandError(f"{name}_PUBLIC is set but {name}_SECRET is missing.")
    return Keypair.random(), True


class Command(BaseCommand):
    help = "Safely bootstrap the Dripay Stellar testnet accounts and seed USDT."

    def handle(self, *args, **options):
        if settings.STELLAR_NETWORK != "testnet":
            raise CommandError("Bootstrap is restricted to Stellar testnet.")

        keypairs = {}
        generated = {}
        for name in ("ISSUER", "FEE_SOURCE", "LIQUIDITY"):
            keypairs[name], generated[name] = _configured_keypair(
                name,
                getattr(settings, f"{name}_PUBLIC"),
                getattr(settings, f"{name}_SECRET"),
            )

        self.stdout.write("Paste these lines into your local environment file and keep the secrets private:")
        for name, keypair in keypairs.items():
            if generated[name]:
                self.stdout.write(self.style.WARNING(f"{name}_PUBLIC={keypair.public_key}"))
                self.stdout.write(self.style.WARNING(f"{name}_SECRET={keypair.secret}"))
            else:
                self.stdout.write(f"{name}_PUBLIC={keypair.public_key}")
                self.stdout.write(f"{name}_SECRET={keypair.secret}")

        server = Server(settings.HORIZON_URL)
        gateway = HorizonGateway.__new__(HorizonGateway)
        gateway.server = server
        gateway.network_passphrase = Network.TESTNET_NETWORK_PASSPHRASE
        gateway.issuer_public = keypairs["ISSUER"].public_key
        gateway.asset = Asset(settings.ASSET_CODE, gateway.issuer_public)
        gateway.fee_source = keypairs["FEE_SOURCE"]

        try:
            for name in ("ISSUER", "FEE_SOURCE", "LIQUIDITY"):
                self._ensure_funded(server, keypairs[name], name)
            for name in ("FEE_SOURCE", "LIQUIDITY"):
                self._ensure_trustline(gateway, keypairs[name], name)
            self._seed_liquidity(gateway, keypairs["ISSUER"], keypairs["LIQUIDITY"])
        except CommandError:
            raise
        except (BaseHorizonError, requests.RequestException) as exc:
            raise CommandError("Horizon bootstrap failed; re-run after confirming testnet availability.") from exc
        self.stdout.write(self.style.SUCCESS("Stellar testnet bootstrap is ready."))

    @staticmethod
    def _account(server, public_key):
        try:
            return server.accounts().account_id(public_key).call()
        except NotFoundError:
            return None

    def _ensure_funded(self, server, keypair, name):
        account = self._account(server, keypair.public_key)
        xlm_balance = (
            (
                Decimal(balance["balance"])
                for balance in account.get("balances", [])
                if balance.get("asset_type") == "native"
            )
            if account
            else iter(())
        )
        current_xlm = next(xlm_balance, Decimal(0))
        if current_xlm >= MIN_ACCOUNT_XLM:
            self.stdout.write(f"{name}: funded.")
            return

        for attempt in range(3):
            try:
                response = requests.get(
                    settings.FRIENDBOT_URL,
                    params={"addr": keypair.public_key},
                    timeout=30,
                )
                response.raise_for_status()
            except requests.RequestException:
                account = self._account(server, keypair.public_key)
                if account:
                    current_xlm = next(
                        (
                            Decimal(balance["balance"])
                            for balance in account.get("balances", [])
                            if balance.get("asset_type") == "native"
                        ),
                        Decimal(0),
                    )
                    if current_xlm >= MIN_ACCOUNT_XLM:
                        return
                if attempt == 2:
                    raise CommandError(f"Friendbot could not fund the {name} account.")
                time.sleep(2**attempt)
            else:
                account = self._account(server, keypair.public_key)
                current_xlm = (
                    next(
                        (
                            Decimal(balance["balance"])
                            for balance in account.get("balances", [])
                            if balance.get("asset_type") == "native"
                        ),
                        Decimal(0),
                    )
                    if account
                    else Decimal(0)
                )
                if current_xlm >= MIN_ACCOUNT_XLM:
                    self.stdout.write(f"{name}: funded.")
                    return
                if attempt == 2:
                    raise CommandError(f"Friendbot did not adequately fund the {name} account.")
                time.sleep(2**attempt)

    def _ensure_trustline(self, gateway, keypair, name):
        account = self._account(gateway.server, keypair.public_key)
        if not account:
            raise CommandError(f"The {name} account is not funded.")
        has_trustline = any(
            balance.get("asset_code") == settings.ASSET_CODE and balance.get("asset_issuer") == gateway.issuer_public
            for balance in account.get("balances", [])
        )
        if has_trustline:
            self.stdout.write(f"{name}: trustline ready.")
            return
        base_key = f"bootstrap-trustline:{keypair.public_key}"
        key = base_key
        suffix = 0
        while StellarTx.objects.filter(idempotency_key=key, status="SUCCESS").exists():
            suffix += 1
            key = f"{base_key}:repair:{suffix}"
        tx = gateway._submit(
            keypair,
            "BOOTSTRAP",
            [ChangeTrust(asset=gateway.asset, source=keypair.public_key)],
            key,
        )
        if tx.status != "SUCCESS":
            raise CommandError(f"The {name} trustline transaction did not succeed.")
        account = self._account(gateway.server, keypair.public_key)
        if not account or not any(
            balance.get("asset_code") == settings.ASSET_CODE and balance.get("asset_issuer") == gateway.issuer_public
            for balance in account.get("balances", [])
        ):
            raise CommandError(f"The {name} trustline was not confirmed by Horizon.")
        self.stdout.write(f"{name}: trustline created.")

    def _seed_liquidity(self, gateway, issuer, liquidity):
        account = self._account(gateway.server, liquidity.public_key)
        current = next(
            (
                Decimal(balance["balance"])
                for balance in account.get("balances", [])
                if balance.get("asset_code") == settings.ASSET_CODE
                and balance.get("asset_issuer") == gateway.issuer_public
            ),
            Decimal(0),
        )
        deficit = BOOTSTRAP_BALANCE_USDT - current
        if deficit <= 0:
            self.stdout.write("Liquidity: seed balance already funded.")
            return
        sequence = account.get("sequence", "0")
        key = f"bootstrap-seed:{liquidity.public_key}:{sequence}:{current}"
        tx = gateway._submit(
            issuer,
            "BOOTSTRAP",
            [
                Payment(
                    destination=liquidity.public_key,
                    asset=gateway.asset,
                    amount=to_stellar_amount(deficit),
                    source=issuer.public_key,
                )
            ],
            key,
        )
        if tx.status != "SUCCESS":
            raise CommandError("The liquidity seed transaction did not succeed.")
        funded = gateway.get_balances(liquidity.public_key).get("USDT", Decimal(0))
        if funded < BOOTSTRAP_BALANCE_USDT:
            raise CommandError("Horizon did not confirm the requested liquidity seed balance.")
        self.stdout.write(f"Liquidity: seeded to {BOOTSTRAP_BALANCE_USDT} {settings.ASSET_CODE}.")
