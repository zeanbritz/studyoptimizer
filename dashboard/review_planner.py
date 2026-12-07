"""Build a stable daily study plan against each subject's exam deadline."""

from bisect import bisect_right
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, timedelta
from hashlib import sha256
from math import ceil
import json

from django.db import transaction
from django.db.models import Count, Max, Q
from django.utils import timezone

from accounts.entitlements import accessible_subjects
from exams.models import AssessmentEvent
from learning.models import KnowledgeUnit, Note, StudentKnowledge
from .models import DailyReviewPlan, StudyAvailability, StudyProfile, SubjectRevisionPlan, SubjectTextbook


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MINUTES_PER_SUMMARY_PAGE = 3
MINUTES_PER_NOTE = 2
TARGET_MASTERY = 6
CATCH_UP_DAYS = 3
DAY = timedelta(days=1)
REVIEW_INTERVAL_DAYS = (1, 1, 2, 4, 7, 14, 30)
REVIEW_RELATIONS = {
    KnowledgeUnit.KnowledgeType.DEFINITION: "definition",
    KnowledgeUnit.KnowledgeType.FORMULA: "formula",
    KnowledgeUnit.KnowledgeType.BULLET_LIST: "bullet_list",
    KnowledgeUnit.KnowledgeType.STEPS: "step_list",
    KnowledgeUnit.KnowledgeType.COMPARISON: "comparison",
}


def _reviewable_units(user):
    valid = Q()
    for kind, relation in REVIEW_RELATIONS.items():
        valid |= Q(knowledge_type=kind, **{f"{relation}__isnull": False})
    return KnowledgeUnit.objects.filter(subject__in=accessible_subjects(user), active=True).filter(valid)


def _time_minutes(value):
    try:
        hours, minutes = map(int, value.split(":"))
        if 0 <= hours <= 24 and 0 <= minutes < 60 and (hours < 24 or minutes == 0):
            return hours * 60 + minutes
    except (AttributeError, TypeError, ValueError):
        pass
    return 0


def weekly_minutes(user):
    """Respect the saved weekdays, including explicit days off."""
    availability = StudyAvailability.objects.filter(user=user).first()
    if availability:
        return [
            _time_minutes(getattr(availability, f"{day}_time"))
            if getattr(availability, f"{day}_enabled") else 0
            for day in WEEKDAYS
        ]
    profile = StudyProfile.objects.filter(user=user).first()
    fallback = round(profile.study_hours * 60 / 7) if profile and profile.study_hours else 30
    return [fallback] * 7


def final_exam_dates(subjects, day):
    """Use the last upcoming unfinished exam as the planning deadline."""
    calendar = dict(
        AssessmentEvent.objects.filter(
            subject_id__in=[subject.pk for subject in subjects], date__gte=day,
            kind=AssessmentEvent.Kind.EXAM, completed_at__isnull=True,
        ).order_by().values("subject_id").annotate(final=Max("date")).values_list("subject_id", "final")
    )
    return {
        subject.pk: calendar.get(subject.pk) or (
            subject.exam_date if subject.exam_date and subject.exam_date >= day else None
        )
        for subject in subjects
    }


def study_minutes_between(start, end, week):
    """Sum an inclusive interval without stepping through distant calendar dates."""
    count = max(0, (end - start).days + 1)
    weeks, extra = divmod(count, 7)
    return weeks * sum(week) + sum(week[(start.weekday() + offset) % 7] for offset in range(extra))


def study_day_count(start, end, week):
    return study_minutes_between(start, end, [int(minutes > 0) for minutes in week])


def subject_study_window(day, exam, revision_days):
    """Return calendar deadlines for mastery and for completing textbook pages."""
    if exam is None:
        return None, None
    last = max(day, exam - DAY)
    target = exam - DAY * (CATCH_UP_DAYS + 1)
    if target < day:
        target = last
    # A very long revision period means the intended textbook cutoff has passed.
    cutoff = last - DAY * min(revision_days, (last - day).days + 1)
    return target, min(target, cutoff)


def _days_through(day, deadline):
    return (deadline - day).days + 1


def _on(value):
    return timezone.localdate(value) if value else None


def completed_daily_review(progress, day):
    """An incorrect answer leaves today's assignment in place."""
    return bool(progress and progress.last_correct_review and _on(progress.last_correct_review) >= day)


def _due(progress, day):
    return not progress or not progress.next_review or _on(progress.next_review) <= day


def _attempt_minutes(unit, progress):
    """Use the item estimate plus an allowance for likely retries."""
    mastery = progress.mastery_level if progress else 0
    retries = int(mastery < 3 or bool(progress and progress.incorrect_count))
    if progress and progress.review_count and progress.incorrect_count / progress.review_count >= 0.25:
        retries = 2
    return max(1, unit.estimated_minutes) * (1 + retries)


@dataclass
class ReviewTarget:
    stages: int = 0
    urgent: int = 0
    choices: list = field(default_factory=list)

    def assign(self, days_left):
        quota = max(self.urgent, (self.stages + days_left - 1) // days_left)
        return [item_id for _, item_id in sorted(self.choices)[:quota]]


def _allocate_maintenance(maintenance, available, review_ids, note_ids):
    """Only practice with no exam deadline uses spare study time."""
    queues = {
        key: deque((item_id, cost) for _, item_id, cost in sorted(items))
        for key, items in maintenance.items()
    }
    minutes = dict.fromkeys(queues, 0)
    while available > 0 and queues:
        key = min(queues, key=minutes.__getitem__)
        item_id, cost = queues[key].popleft()
        if not queues[key]:
            del queues[key]
        if cost <= available:
            assigned = note_ids if key[1] == "note" else review_ids
            assigned.append(item_id)
            minutes[key] += cost
            available -= cost


def _build_plan(day, week, subjects, exams, revision, books, notes, units, progress, previous):
    windows = {s.pk: subject_study_window(day, exams[s.pk], revision.get(s.pk, 0)) for s in subjects}
    targets = defaultdict(ReviewTarget)
    note_groups = defaultdict(list)
    maintenance = defaultdict(list)
    forecasts = {
        s.pk: {"subject_id": s.pk, "subject": s.name, "exam_date": exams[s.pk].isoformat(),
               "target_date": windows[s.pk][0].isoformat(), "pending": 0, "mastered": 0,
               "pages": 0, "unread_notes": 0, "not_mastered_by_exam": 0, "past_textbook_cutoff": False}
        for s in subjects if exams[s.pk]
    }
    obligations = defaultdict(list)
    costs = {}

    for unit in units:
        state = progress.get(unit.pk)
        level = min(TARGET_MASTERY, state.mastery_level if state else 0)
        last_correct = _on(state.last_correct_review) if state else None
        completed = completed_daily_review(state, day)
        subject_id = unit.subject_id
        target, _ = windows[subject_id]
        cost = costs[unit.pk] = _attempt_minutes(unit, state)
        key = (subject_id, unit.knowledge_type)
        due = _due(state, day)
        if target is None:
            if not completed:
                maintenance[key].append(((not due, level, last_correct or date.min, unit.pk), unit.pk, cost))
            continue
        if level == TARGET_MASTERY:
            forecasts[subject_id]["mastered"] += 1
            continue

        stages = TARGET_MASTERY - level
        hard_deadline = max(day, exams[subject_id] - DAY)
        # Each successful level needs a separate day in the deadline plan.
        for later_levels in range(stages):
            spacing = DAY * later_levels
            obligations[subject_id].append((max(day, target - spacing), max(day, hard_deadline - spacing), cost))
        forecasts[subject_id]["pending"] += 1
        study_days = study_day_count(day + DAY if completed else day, hard_deadline, week)
        if stages > study_days or cost > max(week):
            forecasts[subject_id]["not_mastered_by_exam"] += 1

        lane = targets[key]
        lane.stages += stages
        if not completed:
            lane.urgent += int(stages >= _days_through(day, target))
            # Hold one slot per item per day. Spaced dates order equally urgent
            # work, but a later spaced date cannot block progress before an exam.
            rank = (-stages, not due, last_correct or date.min, unit.pk)
            lane.choices.append((rank, unit.pk))

    for note in notes:
        target, _ = windows[note.subject_id]
        read_on = note.last_studied_date
        if target and not read_on:
            note_groups[note.subject_id].append(note.pk)
            forecasts[note.subject_id]["unread_notes"] += 1
            obligations[note.subject_id].append(
                (target, max(day, exams[note.subject_id] - DAY), MINUTES_PER_NOTE),
            )
        elif target is None and read_on != day:
            maintenance[note.subject_id, "note"].append(((read_on or date.min, note.pk), note.pk, MINUTES_PER_NOTE))

    page_targets = {}
    for book in books:
        target, cutoff = windows[book.subject_id]
        remaining = book.page_count - book.pages_summarized
        if target is None or remaining <= 0:
            continue
        forecast = forecasts[book.subject_id]
        forecast["pages"] += remaining
        forecast["past_textbook_cutoff"] |= cutoff < day
        # Unfinished pages can still be covered if their revision cutoff passed.
        page_deadline = cutoff if cutoff >= day else target
        obligations[book.subject_id].append(
            (page_deadline, max(day, exams[book.subject_id] - DAY), remaining * MINUTES_PER_SUMMARY_PAGE),
        )
        if book.last_summary_date != day:
            days = _days_through(day, page_deadline)
            page_targets[str(book.pk)] = (remaining + days - 1) // days

    backlog = sum(len(lane.choices) for lane in targets.values())
    backlog += sum(sum(not rank[0] for rank, _, _ in group)
                   for (_, kind), group in maintenance.items() if kind in REVIEW_RELATIONS)

    if previous:
        # A timetable edit can update the forecast without refilling today's
        # required targets after the student completes some of them.
        dated_unit_ids = {unit.pk for unit in units if exams[unit.subject_id]}
        dated_note_ids = {note.pk for note in notes if exams[note.subject_id]}
        review_ids = [pk for pk in previous.knowledge_unit_ids if pk in dated_unit_ids]
        note_ids = [pk for pk in previous.study_targets["notes"] if pk in dated_note_ids]
        page_targets = previous.study_targets["books"]
    else:
        review_ids = [
            item_id for (subject_id, _), lane in targets.items()
            for item_id in lane.assign(_days_through(day, windows[subject_id][0]))
        ]
        note_ids = []
        for subject_id, ids in note_groups.items():
            days = _days_through(day, windows[subject_id][0])
            note_ids.extend(ids[:(len(ids) + days - 1) // days])

    required_minutes = (sum(costs[pk] for pk in review_ids) + len(note_ids) * MINUTES_PER_NOTE
                        + sum(page_targets.values()) * MINUTES_PER_SUMMARY_PAGE)
    spare = week[day.weekday()] - required_minutes
    _allocate_maintenance(maintenance, spare, review_ids, note_ids)
    outlook = _capacity_forecast(day, week, forecasts, obligations)
    return review_ids, note_ids, page_targets, outlook, backlog, sum(costs[pk] for pk in review_ids)


def _shortfall_by_date(day, week, commitments):
    running = shortfall = 0
    result = {}
    for deadline, minutes in sorted(commitments.items()):
        running += minutes
        shortfall = max(shortfall, running - study_minutes_between(day, deadline, week))
        result[deadline] = shortfall
    return result


def _capacity_forecast(day, week, forecasts, obligations):
    """Compare cumulative work with the shared hours before each deadline."""
    targets, exams = defaultdict(int), defaultdict(int)
    for demands in obligations.values():
        for target, exam, minutes in demands:
            targets[target] += minutes
            exams[exam] += minutes
    target_risk = _shortfall_by_date(day, week, targets)
    exam_risk = _shortfall_by_date(day, week, exams)

    def at(values, end):
        dates = sorted(values)
        position = bisect_right(dates, end)
        return values[dates[position - 1]] if position else 0

    for data in forecasts.values():
        exam = date.fromisoformat(data["exam_date"])
        target = date.fromisoformat(data["target_date"])
        data["shortfall_minutes"] = at(exam_risk, max(day, exam - DAY))
        data["buffer_pressure"] = at(target_risk, target) > 0
        data["shortfall_hours"] = ceil(data["shortfall_minutes"] / 60)
    return sorted(forecasts.values(), key=lambda record: (record["exam_date"], record["subject"]))


def get_daily_review_plan(user, day=None):
    day = day or timezone.localdate()
    week = weekly_minutes(user)
    subjects = list(accessible_subjects(user).order_by("pk"))
    exams = final_exam_dates(subjects, day)
    subject_ids = [subject.pk for subject in subjects]
    revision = dict(SubjectRevisionPlan.objects.filter(subject_id__in=subject_ids)
                    .values_list("subject_id", "revision_days"))
    books = list(SubjectTextbook.objects.filter(subject_id__in=subject_ids).order_by("pk"))
    notes = list(Note.objects.filter(subject_id__in=subject_ids).only("subject_id", "last_studied_date").order_by("pk"))
    units = list(_reviewable_units(user).only("subject_id", "knowledge_type", "estimated_minutes").order_by("pk"))
    deadline_inputs = (
        9, [(s.pk, s.name, exams[s.pk], revision.get(s.pk)) for s in subjects],
        [(b.pk, b.subject_id, b.page_count) for b in books],
        [(n.pk, n.subject_id) for n in notes],
        [(u.pk, u.subject_id, u.knowledge_type) for u in units],
    )
    deadline_key = sha256(json.dumps(deadline_inputs, default=str).encode()).hexdigest()
    signature_data = (deadline_key, week, [u.estimated_minutes for u in units])
    signature = sha256(json.dumps(signature_data).encode()).hexdigest()
    existing = DailyReviewPlan.objects.filter(user=user, day=day).first()
    if existing and existing.settings_signature == signature:
        return existing
    previous = existing if existing and existing.study_targets.get("deadline_key") == deadline_key else None

    progress = {
        record.knowledge_unit_id: record
        for record in StudentKnowledge.objects.filter(student=user, knowledge_unit_id__in=[u.pk for u in units])
    }
    ids, note_ids, page_targets, forecasts, backlog, review_minutes = _build_plan(
        day, week, subjects, exams, {key: value or 0 for key, value in revision.items()},
        books, notes, units, progress, previous,
    )
    available = week[day.weekday()]
    book_minutes = sum(page_targets.values()) * MINUTES_PER_SUMMARY_PAGE
    data = {
        "knowledge_unit_ids": ids, "settings_signature": signature,
        "available_minutes": available, "summary_minutes": book_minutes,
        "summary_shortfall_minutes": 0,
        "review_minutes": review_minutes,
        "overdue_count": backlog,
        "study_targets": {
            "notes": note_ids, "books": page_targets, "deadlines": forecasts, "deadline_key": deadline_key,
        },
    }
    with transaction.atomic():
        plan, created = DailyReviewPlan.objects.select_for_update().get_or_create(
            user=user, day=day, defaults=data,
        )
        if not created and plan.settings_signature != signature:
            for key, value in data.items():
                setattr(plan, key, value)
            plan.save(update_fields=[*data, "updated_at"])
    return plan


def remaining_review_ids(user, plan):
    """Keep today's batch until each item has a correct answer."""
    allowed_ids = set(_reviewable_units(user).filter(pk__in=plan.knowledge_unit_ids).values_list("pk", flat=True))
    completed_ids = {
        record.knowledge_unit_id
        for record in StudentKnowledge.objects.filter(student=user, knowledge_unit_id__in=allowed_ids)
        if completed_daily_review(record, plan.day)
    }
    remaining = allowed_ids - completed_ids
    return [item_id for item_id in plan.knowledge_unit_ids if item_id in remaining]


def remaining_study_notes(user, plan):
    return Note.objects.filter(
        subject__in=accessible_subjects(user), pk__in=plan.study_targets.get("notes", []),
    ).exclude(last_studied_date=plan.day)


def exam_deadline_status(user, plan):
    """Show current mastery alongside the daily plan's workload estimate."""
    forecasts = plan.study_targets.get("deadlines", [])
    if not forecasts:
        return []
    subject_ids = [row["subject_id"] for row in forecasts]
    mastery = {
        row["subject_id"]: row
        for row in _reviewable_units(user).filter(subject_id__in=subject_ids)
        .order_by().values("subject_id").annotate(
            total=Count("pk", distinct=True),
            mastered=Count("pk", distinct=True, filter=Q(
                student_progress__student=user, student_progress__mastery_level__gte=TARGET_MASTERY,
            )),
        )
    }
    pages = defaultdict(int)
    for book in SubjectTextbook.objects.filter(subject_id__in=subject_ids):
        pages[book.subject_id] += max(0, book.page_count - book.pages_summarized)
    unread = dict(
        Note.objects.filter(subject_id__in=subject_ids, last_studied_date__isnull=True)
        .order_by().values("subject_id").annotate(total=Count("pk")).values_list("subject_id", "total")
    )
    result = []
    for row in forecasts:
        subject_id = row["subject_id"]
        counts = mastery.get(subject_id, {"total": 0, "mastered": 0})
        result.append({
            **row,
            "mastered": counts["mastered"], "pending": counts["total"] - counts["mastered"],
            "pages": pages[subject_id], "unread_notes": unread.get(subject_id, 0),
            "exam_date": date.fromisoformat(row["exam_date"]),
            "target_date": date.fromisoformat(row["target_date"]),
        })
    return result


def review_capacity_outlook(user, day=None):
    """Return the outlook for the nearest exam for callers using the old API."""
    forecasts = get_daily_review_plan(user, day).study_targets["deadlines"]
    if not forecasts:
        return None
    first = forecasts[0]
    return {**first, "exam_date": date.fromisoformat(first["exam_date"]), "subject_names": first["subject"]}
