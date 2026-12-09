"""Durable live billing worker; also processes user-authorised refund requests."""

import signal
import threading

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.db.models import Q
from django.utils import timezone

from accounts.models import PaystackWebhookReceipt
from accounts.live_receipts import process_live_receipt
from accounts.payment_webhooks import PAYMENT_EVENTS
from accounts.paystack_client import live_billing_enabled
from accounts.refund_service import process_refund_batch
from accounts.subscription_webhooks import SUBSCRIPTION_EVENTS
from accounts.upgrade_service import process_upgrade_batch
from accounts.downgrade_service import process_downgrade_batch
from accounts.reactivation_service import process_reactivation_batch


def process_batch(limit=10):
    if not live_billing_enabled():
        raise CommandError("Live billing is disabled or incorrectly configured. No events processed.")
    receipts = list(PaystackWebhookReceipt.objects.filter(
        mode="live", event_type__in=(*PAYMENT_EVENTS, *SUBSCRIPTION_EVENTS),
        processing_status__in=("received", "retry"),
    ).filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=timezone.now()))
        .order_by("received_at", "pk").values_list("pk", "event_type")[:limit])
    outcomes = []
    for receipt_id, event_type in receipts:
        receipt = process_live_receipt(receipt_id, event_type)
        outcomes.append((receipt.pk, receipt.processing_status, receipt.last_result))
    return outcomes


class Command(BaseCommand):
    help = "Process signed live Paystack receipts. --watch waits for new work; --once runs one batch."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--watch", action="store_true")
        group.add_argument("--once", action="store_true")
        parser.add_argument("--skip-refunds", action="store_true", help="Leave refunds to the separate daily command.")

    def handle(self, *args, **options):
        if not live_billing_enabled():
            raise CommandError("Live billing is disabled or incorrectly configured. No worker started.")
        watch = options["watch"]
        stopped = threading.Event()
        previous = {}
        if watch:
            for sig in (signal.SIGINT, signal.SIGTERM):
                previous[sig] = signal.signal(sig, lambda signum, frame: stopped.set())
        self.stdout.write("Live Paystack inbox worker ready. Only verified notifications update access.")
        try:
            while not stopped.is_set():
                if watch:
                    close_old_connections()
                for receipt_id, state, result in process_batch():
                    self.stdout.write(f"Payment receipt {receipt_id}: {state} ({result})")
                for change_id, state, result in process_upgrade_batch():
                    self.stdout.write(f"Plan change {change_id}: {state} ({result})")
                for change_id, state, result in process_downgrade_batch():
                    self.stdout.write(f"Plan change {change_id}: {state} ({result})")
                for change_id, state, result in process_reactivation_batch():
                    self.stdout.write(f"Plan change {change_id}: {state} ({result})")
                if not options["skip_refunds"]:
                    for refund_id, state, result in process_refund_batch():
                        self.stdout.write(f"Refund request {refund_id}: {state} ({result})")
                if not watch:
                    break
                close_old_connections()
                stopped.wait(30)
        finally:
            if watch:
                close_old_connections()
            for sig, handler in previous.items():
                signal.signal(sig, handler)
