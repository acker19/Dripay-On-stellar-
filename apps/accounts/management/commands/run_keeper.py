import signal
import threading

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.core.keeper import run_keeper_iteration
from apps.core.models import KeeperHeartbeat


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
            run_keeper_iteration()
            stop_event.wait(settings.KEEPER_INTERVAL_SECONDS)
