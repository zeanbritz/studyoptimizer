"""Common dispatcher for committed live inbox receipts."""

from django.db import DatabaseError

from .payment_webhooks import PAYMENT_EVENTS, process_live_payment_receipt
from .subscription_webhooks import State, _finish, process_live_subscription_receipt


def process_live_receipt(receipt_id, event_type):
    process = process_live_payment_receipt if event_type in PAYMENT_EVENTS else process_live_subscription_receipt
    try:
        return process(receipt_id)
    except DatabaseError:
        # The caller must not acknowledge a failure to persist the result.
        raise
    except Exception:
        # Retain the receipt with a safe retry reason, without provider data.
        return _finish(receipt_id, State.RETRY, "processor_error")
