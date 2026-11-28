from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Print testnet platform account setup steps"

    def handle(self, *args, **options):
        try:
            from stellar_sdk import Keypair
        except ImportError:
            self.stdout.write(self.style.ERROR("stellar-sdk is not installed"))
            return
        for name in ("ISSUER","FEE_SOURCE","LIQUIDITY"):
            kp=Keypair.random()
            self.stdout.write(f"{name}_PUBLIC={kp.public_key}")
            self.stdout.write(f"{name}_SECRET={kp.secret}")
