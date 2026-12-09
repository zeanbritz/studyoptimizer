"""Process all currently due live refunds and exit."""

from django.core.management.base import BaseCommand, CommandError

from accounts.refund_service import RefundNotAllowed, process_refund_batch


class Command(BaseCommand):
    help = "Process all currently due live Paystack refunds once, then exit."

    def handle(self, *args, **options):
        try:
            outcomes = process_refund_batch(limit=None)
        except RefundNotAllowed as exc:
            raise CommandError(str(exc)) from None
        for refund_id, state, result in outcomes:
            self.stdout.write(f"Refund request {refund_id}: {state} ({result})")
        self.stdout.write(f"Refund requests processed: {len(outcomes)}")
