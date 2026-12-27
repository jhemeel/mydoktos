"""SMS sending behind a small interface, so providers can be swapped later.

To add a real provider, write a class with a send(to, body) method and point
the SMS_BACKEND setting at it.
"""
from django.conf import settings
from django.utils.module_loading import import_string


class ConsoleBackend:
    """Development only: prints the message. Never use in production."""

    def send(self, to: str, body: str) -> None:
        print(f"[SMS to {to}] {body}")


class LocMemBackend:
    """For tests: keeps messages in memory."""

    outbox: list = []

    def send(self, to: str, body: str) -> None:
        type(self).outbox.append({"to": to, "body": body})


def send_sms(to: str, body: str) -> None:
    backend = import_string(settings.SMS_BACKEND)()
    backend.send(to, body)