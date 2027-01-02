"""Cancel bookings whose payment window has run out, freeing their time slots."""
import time

from django.core.management.base import BaseCommand

from apps.bookings.services import expire_unpaid_appointments


class Command(BaseCommand):
    help = "Cancel unpaid bookings whose payment window has passed. Run it every minute."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Keep running, checking every --interval seconds")
        parser.add_argument("--interval", type=int, default=60, help="Seconds between checks with --loop")

    def handle(self, *args, **options):
        while True:
            count = expire_unpaid_appointments()
            self.stdout.write(f"Cancelled {count} unpaid booking(s).")
            if not options["loop"]:
                return
            time.sleep(options["interval"])