import signal
import threading

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.core.models import KeeperHeartbeat
from apps.disbursements.services import release_due_tranches
from apps.payouts.services import settle_pending_payouts
from apps.wallets.services import retry_pending_wallets


class Command(BaseCommand):
    help = "Run the Dripay keeper loop"

    def handle(self, *args, **options):
        stop_event = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
        self.stdout.write("Keeper started")
        while not stop_event.is_set():
            KeeperHeartbeat.objects.update_or_create(
                name="run_keeper",
                defaults={
                    "last_seen_at": timezone.now(),
                    "details": {"status": "RUNNING"},
                },
            )
            release_due_tranches()
            settle_pending_payouts()
            retry_pending_wallets()
            stop_event.wait(settings.KEEPER_INTERVAL_SECONDS)
