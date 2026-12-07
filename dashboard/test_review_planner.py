from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from exams.models import AssessmentEvent
from learning.models import (
    BulletList,
    Comparison,
    Definition,
    Formula,
    KnowledgeUnit,
    Note,
    StepList,
    StudentKnowledge,
    Subject,
)

from .models import DailyReviewPlan, StudyAvailability, SubjectRevisionPlan, SubjectTextbook
from .review_planner import (
    REVIEW_INTERVAL_DAYS,
    WEEKDAYS,
    get_daily_review_plan,
    remaining_review_ids,
    remaining_study_notes,
    review_capacity_outlook,
)


class ReviewPlannerTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="review_planner", password="Safe-test-password-123!"
        )
        self.subject = Subject.objects.create(user=self.user, name="Biology")
        self.other = Subject.objects.create(user=self.user, name="Physics")
        self.availability = StudyAvailability.objects.create(
            user=self.user,
            monday_enabled=True, monday_time="02:00",
            tuesday_enabled=True, tuesday_time="04:00",
        )

    def add_definitions(self, subject, count):
        for number in range(count):
            unit = KnowledgeUnit.objects.create(
                subject=subject,
                title=f"{subject.name} {number}",
                knowledge_type=KnowledgeUnit.KnowledgeType.DEFINITION,
                estimated_minutes=2,
            )
            Definition.objects.create(
                knowledge_unit=unit, term=unit.title, definition=f"Meaning {number}"
            )

    def add_formulas(self, subject, count):
        for number in range(count):
            unit = KnowledgeUnit.objects.create(
                subject=subject,
                title=f"{subject.name} formula {number}",
                knowledge_type=KnowledgeUnit.KnowledgeType.FORMULA,
                estimated_minutes=2,
            )
            Formula.objects.create(knowledge_unit=unit)

    def add_future_review_items(self, model, knowledge_type, count):
        for number in range(count):
            unit = KnowledgeUnit.objects.create(
                subject=self.subject,
                title=f"{knowledge_type} {number}",
                knowledge_type=knowledge_type,
                estimated_minutes=2,
            )
            if model is BulletList:
                model.objects.create(knowledge_unit=unit, question=unit.title)
            elif model is StepList:
                model.objects.create(knowledge_unit=unit, question=unit.title)
            else:
                model.objects.create(knowledge_unit=unit, name=unit.title)
            StudentKnowledge.objects.create(
                student=self.user,
                knowledge_unit=unit,
                mastery_level=6,
                review_count=6,
                last_reviewed=timezone.now() - timedelta(days=1),
                next_review=timezone.now() + timedelta(days=20),
            )

    def test_longer_day_gets_twice_the_review_capacity(self):
        self.add_definitions(self.subject, 100)
        monday = timezone.localdate()
        monday += timedelta(days=(0 - monday.weekday()) % 7)
        tuesday = monday + timedelta(days=1)
        monday_plan = get_daily_review_plan(self.user, monday)
        tuesday_plan = get_daily_review_plan(self.user, tuesday)
        self.assertEqual(monday_plan.available_minutes, 120)
        self.assertEqual(tuesday_plan.available_minutes, 240)
        self.assertEqual(len(monday_plan.knowledge_unit_ids), 30)
        self.assertEqual(len(tuesday_plan.knowledge_unit_ids), 60)
        self.assertEqual(monday_plan.overdue_count, 100)

    def test_batch_keeps_an_item_until_it_is_answered_correctly(self):
        self.add_definitions(self.subject, 40)
        today = timezone.localdate()
        setattr(self.availability, f"{today.strftime('%A').lower()}_enabled", True)
        setattr(self.availability, f"{today.strftime('%A').lower()}_time", "00:20")
        self.availability.save()
        plan = get_daily_review_plan(self.user, today)
        original = list(plan.knowledge_unit_ids)
        self.assertTrue(original)
        StudentKnowledge.objects.create(
            student=self.user,
            knowledge_unit_id=original[0],
            review_count=1,
            last_reviewed=timezone.now(),
            next_review=timezone.now() + timedelta(days=1),
        )
        self.assertEqual(get_daily_review_plan(self.user, today).knowledge_unit_ids, original)
        self.assertIn(original[0], remaining_review_ids(self.user, plan))

        progress = StudentKnowledge.objects.get(
            student=self.user,
            knowledge_unit_id=original[0],
        )
        progress.last_correct_review = timezone.now()
        progress.save(update_fields=["last_correct_review"])
        self.assertNotIn(original[0], remaining_review_ids(self.user, plan))
        self.assertEqual(len(remaining_review_ids(self.user, plan)), len(original) - 1)

    def test_changed_availability_rebuilds_same_day(self):
        self.add_definitions(self.subject, 40)
        today = timezone.localdate()
        weekday = today.strftime("%A").lower()
        setattr(self.availability, f"{weekday}_enabled", True)
        setattr(self.availability, f"{weekday}_time", "00:40")
        self.availability.save()
        small = get_daily_review_plan(self.user, today)
        self.assertEqual(len(small.knowledge_unit_ids), 10)
        setattr(self.availability, f"{weekday}_time", "01:20")
        self.availability.save()
        larger = get_daily_review_plan(self.user, today)
        self.assertEqual(len(larger.knowledge_unit_ids), 20)

    def test_overdue_textbook_pages_get_a_catch_up_target(self):
        self.add_definitions(self.subject, 100)
        monday = timezone.localdate()
        monday += timedelta(days=(0 - monday.weekday()) % 7)
        self.subject.exam_date = monday + timedelta(days=15)
        self.subject.save(update_fields=["exam_date"])
        SubjectRevisionPlan.objects.create(subject=self.subject, revision_days=2)
        SubjectTextbook.objects.create(subject=self.subject, name="Textbook", page_count=100)
        learning = get_daily_review_plan(self.user, monday)
        revision = get_daily_review_plan(self.user, monday + timedelta(days=13))
        self.assertGreater(learning.summary_minutes, 0)
        self.assertGreater(revision.summary_minutes, 0)
        self.assertTrue(revision.study_targets['deadlines'][0]['past_textbook_cutoff'])
        self.assertGreater(len(revision.knowledge_unit_ids), len(learning.knowledge_unit_ids))

    def test_round_robin_leaves_room_for_small_subject(self):
        self.add_definitions(self.subject, 100)
        self.add_definitions(self.other, 3)
        today = timezone.localdate()
        weekday = today.strftime("%A").lower()
        setattr(self.availability, f"{weekday}_enabled", True)
        setattr(self.availability, f"{weekday}_time", "00:20")
        self.availability.save()
        plan = get_daily_review_plan(self.user, today)
        selected_other = KnowledgeUnit.objects.filter(
            pk__in=plan.knowledge_unit_ids, subject=self.other
        ).count()
        self.assertGreater(selected_other, 0)

    def test_repeated_errors_reserve_two_retries_without_granting_mastery(self):
        self.add_future_review_items(BulletList, KnowledgeUnit.KnowledgeType.BULLET_LIST, 20)
        today = timezone.localdate()
        weekday = today.strftime("%A").lower()
        setattr(self.availability, f"{weekday}_enabled", True)
        setattr(self.availability, f"{weekday}_time", "00:20")
        self.availability.save()
        StudentKnowledge.objects.filter(student=self.user).update(
            mastery_level=1, review_count=4, incorrect_count=2,
        )
        plan = get_daily_review_plan(self.user, today)
        self.assertEqual(len(plan.knowledge_unit_ids), 3)  # 6 min each, not 2.
        self.assertEqual(
            StudentKnowledge.objects.filter(student=self.user, mastery_level=1).count(), 20
        )

    def test_outlook_warns_when_exam_work_exceeds_available_time(self):
        self.add_definitions(self.subject, 100)
        today = timezone.localdate()
        self.subject.exam_date = today + timedelta(days=7)
        self.subject.save(update_fields=["exam_date"])
        outlook = review_capacity_outlook(self.user, today)
        self.assertGreater(outlook["shortfall_minutes"], 0)
        self.assertGreater(outlook["not_mastered_by_exam"], 0)
        self.assertEqual(outlook["exam_date"], self.subject.exam_date)

    def test_explicit_day_off_has_no_assigned_reviews(self):
        self.add_definitions(self.subject, 10)
        today = timezone.localdate()
        weekday = today.strftime("%A").lower()
        setattr(self.availability, f"{weekday}_enabled", False)
        self.availability.save()
        plan = get_daily_review_plan(self.user, today)
        self.assertEqual(plan.available_minutes, 0)
        self.assertEqual(plan.knowledge_unit_ids, [])

    def test_daily_definition_practice_does_not_wait_for_other_review_types(self):
        self.add_definitions(self.subject, 12)
        self.add_formulas(self.subject, 12)
        today = timezone.localdate()
        weekday = today.strftime("%A").lower()
        setattr(self.availability, f"{weekday}_enabled", True)
        setattr(self.availability, f"{weekday}_time", "02:00")
        self.availability.save()
        for unit in KnowledgeUnit.objects.filter(subject=self.subject):
            StudentKnowledge.objects.create(
                student=self.user,
                knowledge_unit=unit,
                mastery_level=6,
                review_count=6,
                last_reviewed=timezone.now() - timedelta(days=1),
                next_review=timezone.now() + timedelta(days=20),
            )

        other_unit = KnowledgeUnit.objects.create(
            subject=self.other,
            title="Due list",
            knowledge_type=KnowledgeUnit.KnowledgeType.BULLET_LIST,
            estimated_minutes=2,
        )
        BulletList.objects.create(
            knowledge_unit=other_unit,
            question="Due list",
        )

        plan = get_daily_review_plan(self.user, today)
        practice_ids = list(
            KnowledgeUnit.objects.filter(
                pk__in=plan.knowledge_unit_ids,
                knowledge_type=KnowledgeUnit.KnowledgeType.DEFINITION,
            ).values_list("pk", flat=True)
        )
        self.assertEqual(len(practice_ids), 12)
        formula_practice_count = KnowledgeUnit.objects.filter(
            pk__in=plan.knowledge_unit_ids,
            knowledge_type=KnowledgeUnit.KnowledgeType.FORMULA,
        ).count()
        self.assertEqual(formula_practice_count, 12)
        self.assertEqual(remaining_review_ids(self.user, plan), plan.knowledge_unit_ids)

        first_progress = StudentKnowledge.objects.get(
            student=self.user,
            knowledge_unit_id=practice_ids[0],
        )
        first_progress.last_correct_review = timezone.now()
        first_progress.save(update_fields=["last_correct_review"])
        self.assertEqual(len(remaining_review_ids(self.user, plan)), len(plan.knowledge_unit_ids) - 1)

    def test_extra_time_can_schedule_more_than_ten_of_each_other_review_type(self):
        self.add_future_review_items(
            BulletList,
            KnowledgeUnit.KnowledgeType.BULLET_LIST,
            12,
        )
        self.add_future_review_items(
            StepList,
            KnowledgeUnit.KnowledgeType.STEPS,
            12,
        )
        self.add_future_review_items(
            Comparison,
            KnowledgeUnit.KnowledgeType.COMPARISON,
            12,
        )
        today = timezone.localdate()
        weekday = today.strftime("%A").lower()
        setattr(self.availability, f"{weekday}_enabled", True)
        setattr(self.availability, f"{weekday}_time", "02:00")
        self.availability.save()

        plan = get_daily_review_plan(self.user, today)

        for knowledge_type in (
            KnowledgeUnit.KnowledgeType.BULLET_LIST,
            KnowledgeUnit.KnowledgeType.STEPS,
            KnowledgeUnit.KnowledgeType.COMPARISON,
        ):
            self.assertEqual(
                KnowledgeUnit.objects.filter(
                    pk__in=plan.knowledge_unit_ids,
                    knowledge_type=knowledge_type,
                ).count(),
                12,
            )

    def test_dashboard_and_subject_list_share_the_same_batch(self):
        self.add_definitions(self.subject, 40)
        self.add_formulas(self.subject, 40)
        today = timezone.localdate()
        weekday = today.strftime("%A").lower()
        setattr(self.availability, f"{weekday}_enabled", True)
        setattr(self.availability, f"{weekday}_time", "02:00")
        self.availability.save()
        self.client.force_login(self.user)
        session = self.client.session
        session["onboarding_complete"] = True
        session["onboarding_subjects"] = [
            {"name": self.subject.name, "database_id": self.subject.pk}
        ]
        session.save()
        dashboard = self.client.get(reverse("dashboard"))
        subject_list = self.client.get(
            reverse("definition_review_list", kwargs={"subject_index": 0})
        )
        self.assertEqual(dashboard.context["due_definition_total"], 15)
        self.assertEqual(dashboard.context["due_formula_total"], 15)
        self.assertEqual(subject_list.context["due_definition_count"], 15)
        self.assertEqual(dashboard.context["review_waiting_count"], 50)

    def test_full_due_assignment_is_visible_in_both_views_and_review_lists(self):
        self.add_definitions(self.subject, 24)
        self.add_formulas(self.subject, 13)
        due_units = list(KnowledgeUnit.objects.filter(subject=self.subject).order_by("pk"))
        now = timezone.now()
        today = timezone.localdate(now)
        weekday = today.strftime("%A").lower()
        setattr(self.availability, f"{weekday}_enabled", True)
        setattr(self.availability, f"{weekday}_time", "03:00")
        self.availability.save()
        StudentKnowledge.objects.bulk_create([
            StudentKnowledge(
                student=self.user, knowledge_unit=unit, mastery_level=2,
                review_count=2, correct_count=2, last_reviewed=now - timedelta(days=2),
                next_review=now - timedelta(days=1),
            )
            for unit in due_units
        ])
        # A short plan already cached for today must be replaced.
        DailyReviewPlan.objects.create(
            user=self.user, day=today, settings_signature="old-planner-version",
            knowledge_unit_ids=[unit.pk for unit in due_units[:10] + due_units[24:29]],
        )
        self.client.force_login(self.user)
        session = self.client.session
        session["onboarding_complete"] = True
        session["onboarding_subjects"] = [{"name": self.subject.name, "database_id": self.subject.pk}]
        session.save()

        def assert_review_counts(definitions, formulas):
            dashboard = self.client.get(reverse("dashboard"))
            self.assertEqual(dashboard.context["due_definition_total"], definitions)
            self.assertEqual(dashboard.context["due_formula_total"], formulas)
            garden = {
                category["id"]: sum(leaf["count"] for leaf in category["leaves"])
                for category in dashboard.context["garden_state"]["categories"]
            }
            self.assertEqual(garden["definitions"], definitions)
            self.assertEqual(garden["formulas"], formulas)
            for kind, count in (("definition", definitions), ("formula", formulas)):
                response = self.client.get(
                    reverse(f"{kind}_review_list", args=[0]), {"review_origin": "standard"},
                )
                self.assertEqual(response.context[f"due_{kind}_count"], count)

        assert_review_counts(24, 13)
        self.assertCountEqual(get_daily_review_plan(self.user, today).knowledge_unit_ids,
                              [unit.pk for unit in due_units])
        StudentKnowledge.objects.filter(
            student=self.user, knowledge_unit__in=due_units[:10] + due_units[24:29],
        ).update(last_correct_review=now)
        assert_review_counts(14, 8)


    def set_daily_time(self, duration):
        for weekday in WEEKDAYS:
            setattr(self.availability, f"{weekday}_enabled", True)
            setattr(self.availability, f"{weekday}_time", duration)
        self.availability.save()

    def add_lists(self, count):
        units = KnowledgeUnit.objects.bulk_create([
            KnowledgeUnit(
                subject=self.subject, title=f"List {i + 1}",
                knowledge_type=KnowledgeUnit.KnowledgeType.BULLET_LIST, estimated_minutes=2,
            )
            for i in range(count)
        ])
        BulletList.objects.bulk_create([
            BulletList(knowledge_unit=unit, question=unit.title) for unit in units
        ])
        return units

    def test_month_to_exam_shows_large_list_library_alongside_textbook_and_notes(self):
        today = timezone.localdate()
        self.set_daily_time("02:00")
        exam = today + timedelta(days=30)
        self.subject.exam_date = exam
        self.subject.save(update_fields=["exam_date"])
        AssessmentEvent.objects.create(subject=self.subject, kind="exam", date=today + timedelta(days=12))
        AssessmentEvent.objects.create(subject=self.subject, kind="exam", date=exam)
        self.add_lists(304)
        book = SubjectTextbook.objects.create(subject=self.subject, name="Textbook", page_count=3000)
        note = Note.objects.create(subject=self.subject, title="New note", content="A note to read.")
        DailyReviewPlan.objects.create(
            user=self.user, day=today, settings_signature="old-cached-plan", knowledge_unit_ids=[],
        )

        self.client.force_login(self.user)
        dashboard = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        plan = dashboard.context["review_plan"]
        assigned = dashboard.context["due_list_total"]
        self.assertEqual(assigned, 68)
        self.assertEqual(len(plan.knowledge_unit_ids), assigned)
        self.assertEqual(plan.study_targets["notes"], [note.pk])
        pages = plan.study_targets["books"][str(book.pk)]
        self.assertGreater(pages, 0)
        self.assertGreater(assigned * 4 + pages * 3 + 2, plan.available_minutes)
        self.assertEqual(dashboard.context["exam_deadlines"][0]["exam_date"], exam)
        self.assertEqual(dashboard.context["exam_deadlines"][0]["pending"], 304)
        self.assertGreater(dashboard.context["exam_deadlines"][0]["shortfall_minutes"], 0)

        garden = next(c for c in dashboard.context["garden_state"]["categories"] if c["id"] == "lists")
        self.assertEqual(sum(leaf["count"] for leaf in garden["leaves"]), assigned)
        for origin in ("standard", "garden"):
            reviews = self.client.get(reverse("list_review_list", args=[0]), {"review_origin": origin})
            self.assertEqual(reviews.context["due_list_count"], assigned)
        study = self.client.get(reverse("book_summary", args=[0]))
        self.assertEqual(study.context["target_total_today"], pages)
        notes = self.client.get(reverse("note_list", args=[self.subject.pk]),
                                {"mode": "subject_review", "review_origin": "standard"})
        self.assertEqual(list(notes.context["notes"]), [note])

        StudentKnowledge.objects.create(
            student=self.user, knowledge_unit_id=plan.knowledge_unit_ids[0],
            mastery_level=6, last_correct_review=timezone.now(),
        )
        updated = self.client.get(reverse("dashboard"))
        self.assertEqual(updated.context["exam_deadlines"][0]["pending"], 303)
        self.assertEqual(updated.context["due_list_total"], assigned - 1)
        self.assertEqual(updated.context["review_plan"].knowledge_unit_ids, plan.knowledge_unit_ids)

    def test_new_day_uses_actual_mastery_and_a_feasible_workload_finishes_before_buffer(self):
        self.set_daily_time("02:00")
        first_day = timezone.localdate()
        self.subject.exam_date = first_day + timedelta(days=31)
        self.subject.save(update_fields=["exam_date"])
        units = self.add_lists(304)
        book = SubjectTextbook.objects.create(subject=self.subject, name="Textbook", page_count=120)
        Note.objects.bulk_create([
            Note(subject=self.subject, title=f"Note {number}", content="Study note")
            for number in range(12)
        ])
        progress = {
            state.knowledge_unit_id: state for state in StudentKnowledge.objects.bulk_create([
                StudentKnowledge(student=self.user, knowledge_unit=unit) for unit in units
            ])
        }
        plan = get_daily_review_plan(self.user, first_day)
        target = self.subject.exam_date - timedelta(days=4)
        self.assertEqual(plan.study_targets["deadlines"][0]["target_date"], target.isoformat())

        day = first_day
        while day <= target:
            plan = get_daily_review_plan(self.user, day)
            if (day - first_day).days in {2, 10}:
                day += timedelta(days=1)
                continue
            pages = plan.study_targets["books"].get(str(book.pk), 0)
            if pages:
                book.pages_summarized += pages
                book.last_summary_date = day
                book.save(update_fields=["pages_summarized", "last_summary_date"])
            Note.objects.filter(pk__in=plan.study_targets["notes"]).update(last_studied_date=day)
            now = timezone.make_aware(datetime.combine(day, time(10)))
            for unit_id in remaining_review_ids(self.user, plan):
                state = progress[unit_id]
                if state.mastery_level < 6:
                    state.mastery_level += 1
                state.review_count += 1
                state.correct_count += 1
                state.last_reviewed = now
                state.last_correct_review = now
                state.next_review = now + timedelta(days=REVIEW_INTERVAL_DAYS[state.mastery_level])
            StudentKnowledge.objects.bulk_update(
                progress.values(),
                ["mastery_level", "review_count", "correct_count", "last_reviewed", "last_correct_review", "next_review"],
            )
            self.assertEqual(remaining_review_ids(self.user, plan), [])
            self.assertEqual(get_daily_review_plan(self.user, day).knowledge_unit_ids, plan.knowledge_unit_ids)
            day += timedelta(days=1)
        self.assertTrue(all(state.mastery_level == 6 for state in progress.values()))
        self.assertEqual(book.pages_summarized, 120)
        self.assertFalse(Note.objects.filter(subject=self.subject, last_studied_date__isnull=True).exists())

    def test_exam_outlook_counts_shared_time_once(self):
        self.set_daily_time("01:00")
        today = timezone.localdate()
        Subject.objects.filter(pk__in=(self.subject.pk, self.other.pk)).update(exam_date=today + timedelta(days=10))
        self.add_definitions(self.subject, 20)
        self.add_definitions(self.other, 20)
        plans = get_daily_review_plan(self.user, today).study_targets["deadlines"]
        self.assertEqual(len(plans), 2)
        self.assertTrue(all(item["shortfall_minutes"] > 0 for item in plans))
        self.assertEqual({item["pending"] for item in plans}, {20})

    def test_exam_pulls_weak_material_forward_even_if_spaced_review_date_is_later(self):
        self.set_daily_time("02:00")
        today = timezone.localdate()
        self.subject.exam_date = today + timedelta(days=30)
        self.subject.save(update_fields=["exam_date"])
        unit = self.add_lists(1)[0]
        StudentKnowledge.objects.create(
            student=self.user, knowledge_unit=unit, mastery_level=2, review_count=2,
            last_correct_review=timezone.now() - timedelta(days=5),
            next_review=timezone.now() + timedelta(days=40),
        )
        plan = get_daily_review_plan(self.user, today)
        self.assertEqual(remaining_review_ids(self.user, plan), [unit.pk])


    def test_exam_targets_stay_the_same_at_zero_two_and_six_saved_hours(self):
        today = timezone.localdate()
        self.subject.exam_date = today + timedelta(days=30)
        self.subject.save(update_fields=["exam_date"])
        self.add_lists(12)
        self.add_definitions(self.subject, 12)
        self.add_formulas(self.subject, 12)
        self.add_future_review_items(StepList, KnowledgeUnit.KnowledgeType.STEPS, 12)
        self.add_future_review_items(Comparison, KnowledgeUnit.KnowledgeType.COMPARISON, 12)
        StudentKnowledge.objects.filter(knowledge_unit__subject=self.subject).delete()
        book = SubjectTextbook.objects.create(subject=self.subject, name="Textbook", page_count=140)
        note = Note.objects.create(subject=self.subject, title="New note", content="A note to read.")

        self.set_daily_time("00:00")
        original = get_daily_review_plan(self.user, today)
        self.assertEqual(original.available_minutes, 0)
        assigned_types = KnowledgeUnit.objects.filter(pk__in=original.knowledge_unit_ids)
        self.assertEqual(assigned_types.count(), 15)
        self.assertEqual(assigned_types.values("knowledge_type").distinct().count(), 5)
        self.assertEqual(original.study_targets["notes"], [note.pk])
        self.assertEqual(original.study_targets["books"], {str(book.pk): 6})
        self.assertGreater(original.study_targets["deadlines"][0]["shortfall_minutes"], 0)

        # Editing availability after answering correctly keeps the day's
        # original assignments and never refills the completed slot.
        completed_id = original.knowledge_unit_ids[0]
        StudentKnowledge.objects.create(
            student=self.user, knowledge_unit_id=completed_id, mastery_level=1,
            last_correct_review=timezone.now(),
        )
        for hours in ("02:00", "06:00"):
            self.set_daily_time(hours)
            updated = get_daily_review_plan(self.user, today)
            self.assertEqual(updated.knowledge_unit_ids, original.knowledge_unit_ids)
            self.assertNotIn(completed_id, remaining_review_ids(self.user, updated))
            self.assertEqual(updated.study_targets["notes"], original.study_targets["notes"])
            self.assertEqual(updated.study_targets["books"], original.study_targets["books"])
            self.assertEqual(updated.study_targets["deadlines"][0]["shortfall_minutes"], 0)

    def test_daily_notes_include_previous_reads_and_prioritize_lower_counts(self):
        today = timezone.localdate()
        self.set_daily_time("00:00")
        self.subject.exam_date = today + timedelta(days=30)
        self.subject.save(update_fields=["exam_date"])
        frequent = Note.objects.create(
            subject=self.subject, title="Often read", content="Study note",
            study_count=4, last_studied_date=today - timedelta(days=1),
        )
        first = Note.objects.create(subject=self.subject, title="Newer note", content="Study note")
        other = Note.objects.create(
            subject=self.other, title="Other subject", content="Study note",
            study_count=1, last_studied_date=today - timedelta(days=1),
        )

        plan = get_daily_review_plan(self.user, today)
        self.assertCountEqual(plan.study_targets["notes"], [first.pk, frequent.pk, other.pk])

        self.client.force_login(self.user)
        response = self.client.get(reverse("note_list", args=[self.subject.pk]),
                                   {"mode": "subject_review", "review_origin": "standard"})
        self.assertEqual(list(response.context["notes"]), [first, frequent])
        reading_url = reverse("note_detail", args=[first.pk])
        response = self.client.get(reading_url, {"mode": "subject_review", "review_origin": "standard", "start": 1})
        self.assertEqual(response.context["next_note"], frequent)
        for _ in range(2):
            response = self.client.post(reading_url, {
                "action": "next_note", "mode": "subject_review", "review_origin": "standard",
            })
            self.assertEqual(response.status_code, 302)
        first.refresh_from_db()
        self.assertEqual(first.study_count, 1)
        self.assertEqual(first.last_studied_date, today)
        self.assertEqual(list(remaining_study_notes(self.user, plan)), [other, frequent])
        tomorrow = get_daily_review_plan(self.user, today + timedelta(days=1))
        self.assertCountEqual(tomorrow.study_targets["notes"], [first.pk, frequent.pk, other.pk])
        self.assertEqual(list(remaining_study_notes(self.user, tomorrow)), [first, other, frequent])
