"""Visit counting for signed-in customer accounts."""

from datetime import timedelta

from django.db import DatabaseError
from django.db.models import Case, F, PositiveIntegerField, Q, When
from django.utils import timezone

from .models import User


VISIT_INACTIVITY = timedelta(minutes=30)


def is_activity_customer(user):
    return bool(
        user and user.is_authenticated and user.is_active
        and not user.is_staff and not user.is_superuser
    )


def record_visit(user):
    """Refresh last seen and increment only on the first request of a visit."""
    now = timezone.now()
    new_visit = Q(last_seen_at__isnull=True) | Q(last_seen_at__lte=now - VISIT_INACTIVITY)
    try:
        # One conditional update keeps visits consistent across concurrent tabs
        # and devices. An older request must never move the timestamp backwards.
        User.objects.filter(
            Q(last_seen_at__isnull=True) | Q(last_seen_at__lt=now),
            pk=user.pk,
            is_active=True,
            is_staff=False,
            is_superuser=False,
        ).update(
            last_seen_at=now,
            visit_count=Case(
                When(new_visit, then=F("visit_count") + 1),
                default=F("visit_count"),
                output_field=PositiveIntegerField(),
            ),
        )
    except DatabaseError:
        # Visit metrics must not interrupt the site during a schema update.
        pass
