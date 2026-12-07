"""Build a stable daily study plan against each subject's exam deadline."""

from bisect import bisect_right
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import cache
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


def subject_study_window(day, exam, revision_days, week):
    """Return the target and textbook cutoff, based on the same exam deadline."""
    if exam is None:
        return None, None
    last = max(day, exam - DAY)
    # Keep three calendar days clear when the student still has a study day
    # before the buffer. Unfinished work can use the buffer as the exam nears.
    target = exam - DAY * (CATCH_UP_DAYS + 1)
    if target < day or not study_minutes_between(day, target, week):
        target = last
    if not revision_days:
        return target, target
    if revision_days >= study_day_count(day, last, week):
        return target, day - DAY
    # Find the last day before the requested number of revision sessions.
    low, high = day.toordinal(), last.toordinal()
    while low < high:
        mid = (low + high + 1) // 2
        if study_day_count(date.fromordinal(mid) + DAY, last, week) >= revision_days:
            low = mid
        else:
            high = mid - 1
    return target, min(target, date.fromordinal(low))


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


def _latest_start(day, target, stages, week):
    """The last study day from which one correct answer a day can suffice."""
    if study_day_count(day, target, week) < stages:
        return day
    low, high = day.toordinal(), target.toordinal()
    while low < high:
        mid = (low + high + 1) // 2
        if study_day_count(date.fromordinal(mid), target, week) >= stages:
            low = mid
        else:
            high = mid - 1
    return date.fromordinal(low)


@dataclass
class Lane:
    kind: str
    day_target: float = 0
    deadline: date = date.max
    choices: deque = field(default_factory=deque)
    minutes: int = 0
    first_pass_target: float = 0

    def take(self, available):
        """Take one task that fits, rotating textbooks a page at a time."""
        for _ in range(len(self.choices)):
            item_id, cost, remaining = self.choices.popleft()
            if cost <= available:
                if remaining > 1:
                    self.choices.append((item_id, cost, remaining - 1))
                self.minutes += cost
                return item_id, cost
        return None


def _allocate(lanes, available, review_ids, note_ids, page_targets, *, paced):
    while available > 0:
        candidates = [
            lane for lane in lanes
            if lane.choices and (not paced or lane.minutes < lane.day_target)
        ]
        if not candidates:
            break
        lane = min(candidates, key=lambda lane: (
            lane.minutes > 0,
            lane.minutes / lane.day_target if paced else lane.minutes,
            lane.deadline,
            -lane.day_target,
        ))
        selected = lane.take(available)
        if selected is None:
            continue
        item_id, cost = selected
        if lane.kind == "book":
            page_targets[str(item_id)] += 1
        elif lane.kind == "note":
            note_ids.append(item_id)
        else:
            review_ids.append(item_id)
        available -= cost
    return available


def _build_plan(day, week, subjects, exams, revision, books, notes, units, progress):
    available = week[day.weekday()]
    windows = {s.pk: subject_study_window(day, exams[s.pk], revision.get(s.pk, 0), week) for s in subjects}
    lanes = {}
    maintenance = defaultdict(list)
    forecasts = {
        s.pk: {"subject_id": s.pk, "subject": s.name, "exam_date": exams[s.pk].isoformat(),
               "target_date": windows[s.pk][0].isoformat(), "pending": 0, "mastered": 0,
               "pages": 0, "unread_notes": 0, "not_mastered_by_exam": 0, "past_textbook_cutoff": False}
        for s in subjects if exams[s.pk]
    }
    obligations = defaultdict(list)

    @cache
    def start_by(target, stages):
        return _latest_start(day, target, stages, week)


    def lane_for(subject_id, kind, cutoff):
        return lanes.setdefault((subject_id, kind), Lane(kind, deadline=cutoff or date.max))

    def add_work(subject_id, lane, minutes, hard_deadline):
        capacity = max(1, study_minutes_between(day, lane.deadline, week))
        lane.day_target += minutes * available / capacity
        obligations[subject_id].append((lane.deadline, hard_deadline, minutes))

    for unit in units:
        state = progress.get(unit.pk)
        level = min(TARGET_MASTERY, state.mastery_level if state else 0)
        last_correct = _on(state.last_correct_review) if state else None
        completed = completed_daily_review(state, day)
        subject_id = unit.subject_id
        target, _ = windows[subject_id]
        exam = exams[subject_id]
        task_cost = _attempt_minutes(unit, state)
        due = _due(state, day)
        key = (subject_id, unit.knowledge_type)
        lane = lane_for(subject_id, unit.knowledge_type, target)
        if target is None or level == TARGET_MASTERY:
            if target:
                forecasts[subject_id]["mastered"] += 1
            if not completed and (target is None or due):
                maintenance[key].append(((not due, level, last_correct or date.min, unit.pk), unit.pk, task_cost))
            continue

        stages = TARGET_MASTERY - level
        latest_start = start_by(target, stages)
        hard_deadline = max(day, exam - DAY)
        # Each successful level needs a study day of its own. Give its work
        # an earlier milestone instead of putting all six levels on exam eve.
        for levels_left in range(1, stages + 1):
            milestone = start_by(target, levels_left)
            obligations[subject_id].append((milestone, start_by(hard_deadline, levels_left), task_cost))
        capacity = max(1, study_minutes_between(day, target, week))
        lane.day_target += stages * task_cost * available / capacity
        start_capacity = max(1, study_minutes_between(day, latest_start, week))
        lane.first_pass_target += task_cost * available / start_capacity
        forecasts[subject_id]["pending"] += 1
        days_left = study_day_count(day + DAY if completed else day, hard_deadline, week)
        if stages > days_left or task_cost > max(week):
            forecasts[subject_id]["not_mastered_by_exam"] += 1

        gap = min(REVIEW_INTERVAL_DAYS[level], max(1, study_day_count(day, target, week) // (2 * stages)))
        ready = not last_correct or (day - last_correct).days >= gap or day >= latest_start
        if not completed and (due or ready):
            # Old next-review timestamps can be brought forward for an exam.
            rank = (latest_start, last_correct or date.min, level, unit.pk)
            lane.choices.append((rank, unit.pk, task_cost))

    for note in notes:
        target, _ = windows[note.subject_id]
        read_on = note.last_studied_date
        if target and not read_on:
            lane = lane_for(note.subject_id, "note", target)
            lane.choices.append(((note.pk,), note.pk, MINUTES_PER_NOTE))
            forecasts[note.subject_id]["unread_notes"] += 1
            add_work(note.subject_id, lane, MINUTES_PER_NOTE, max(day, exams[note.subject_id] - DAY))
        elif target is None and read_on != day:
            maintenance[note.subject_id, "note"].append(((read_on or date.min, note.pk), note.pk, MINUTES_PER_NOTE))

    for book in books:
        exam = exams[book.subject_id]
        if not exam or book.pages_summarized >= book.page_count:
            continue
        target, cutoff = windows[book.subject_id]
        remaining = book.page_count - book.pages_summarized
        estimates = forecasts[book.subject_id]
        estimates["pages"] += remaining
        estimates["past_textbook_cutoff"] |= cutoff < day
        lane = lane_for(book.subject_id, "book", cutoff)
        add_work(book.subject_id, lane, remaining * MINUTES_PER_SUMMARY_PAGE, cutoff)
        if cutoff >= day and book.last_summary_date != day:
            lane.choices.append((book.pk, MINUTES_PER_SUMMARY_PAGE, remaining))

    for lane in lanes.values():
        lane.day_target = max(lane.day_target, lane.first_pass_target)
        if lane.kind != "book":
            lane.choices = deque((item_id, cost, 1) for _, item_id, cost in sorted(lane.choices))
    backlog = sum(len(lane.choices) for lane in lanes.values() if lane.kind in REVIEW_RELATIONS)
    backlog += sum(sum(not rank[0] for rank, _, _ in group)
                   for (_, kind), group in maintenance.items() if kind in REVIEW_RELATIONS)

    review_ids, note_ids, page_targets = [], [], defaultdict(int)
    budget = _allocate(list(lanes.values()), available, review_ids, note_ids, page_targets, paced=True)
    # Use spare time for ready, unmastered exam reviews before maintenance.
    exam_reviews = [lane for lane in lanes.values() if lane.kind in REVIEW_RELATIONS]
    budget = _allocate(exam_reviews, budget, review_ids, note_ids, page_targets, paced=False)
    optional = [
        Lane(kind, choices=deque((item_id, cost, 1) for _, item_id, cost in sorted(items)))
        for (_, kind), items in maintenance.items()
    ]
    _allocate(optional, budget, review_ids, note_ids, page_targets, paced=False)
    outlook = _capacity_forecast(day, week, forecasts, obligations)
    return review_ids, note_ids, dict(page_targets), outlook, backlog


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
    signature_data = (
        8, week, [(s.pk, s.name, exams[s.pk], revision.get(s.pk)) for s in subjects],
        [(b.pk, b.subject_id, b.page_count) for b in books],
        [(n.pk, n.subject_id) for n in notes],
        [(u.pk, u.subject_id, u.knowledge_type, u.estimated_minutes) for u in units],
    )
    signature = sha256(json.dumps(signature_data, default=str).encode()).hexdigest()
    existing = DailyReviewPlan.objects.filter(user=user, day=day, settings_signature=signature).first()
    if existing:
        return existing

    progress = {
        record.knowledge_unit_id: record
        for record in StudentKnowledge.objects.filter(student=user, knowledge_unit_id__in=[u.pk for u in units])
    }
    ids, note_ids, page_targets, forecasts, backlog = _build_plan(
        day, week, subjects, exams, {key: value or 0 for key, value in revision.items()},
        books, notes, units, progress,
    )
    available = week[day.weekday()]
    book_minutes = sum(page_targets.values()) * MINUTES_PER_SUMMARY_PAGE
    data = {
        "knowledge_unit_ids": ids, "settings_signature": signature,
        "available_minutes": available, "summary_minutes": book_minutes,
        "summary_shortfall_minutes": 0,
        "review_minutes": available - book_minutes - len(note_ids) * MINUTES_PER_NOTE,
        "overdue_count": backlog,
        "study_targets": {"notes": note_ids, "books": page_targets, "deadlines": forecasts},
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
