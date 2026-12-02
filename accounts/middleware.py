from copy import deepcopy
from datetime import date, datetime

from django.db import DatabaseError
from django.urls import Resolver404, resolve
from django.utils import timezone

from .activity import is_activity_customer, record_visit
from .models import UserActivity


PAGE_ACTIVITY_LABELS = {
    "dashboard": "Viewed Today's Plan",
    "onboarding": "Viewed study setup",
    "goals": "Viewed study goals",
    "subject_detail": "Opened a subject",
    "book_summary": "Opened Study",
    "definition": "Viewed definitions",
    "formula_list": "Viewed formulas",
    "definition_list": "Viewed definitions",
    "list_review_list": "Opened list review",
    "step_review_list": "Opened steps review",
    "note_list": "Opened notes",
    "comparison_review_list": "Opened comparison review",
    "review": "Opened Review",
    "review_definitions": "Opened definition review",
    "review_formulas": "Opened formula review",
    "review_lists": "Opened list review",
    "review_steps": "Opened steps review",
    "review_notes": "Opened notes review",
    "review_comparisons": "Opened comparison review",
    "progress": "Viewed Progress",
    "calendar": "Viewed Exams & Assessments",
    "my_plan": "Viewed Profile",
    "definition_pdf_lab": "Opened Auto Summarize",
    "review_formula": "Opened a formula review",
    "review_definition": "Opened a definition review",
    "review_list": "Opened a list review",
    "read_review_item": "Read a review item",
}


STUDY_ACTIVITY_LABELS = {
    "create_formula": "Added a formula",
    "edit_formula": "Updated a formula",
    "delete_formula": "Deleted a formula",
    "create_definition": "Added a definition",
    "edit_definition": "Updated a definition",
    "delete_definition": "Deleted a definition",
    "create_list": "Added a list",
    "edit_list": "Updated a list",
    "delete_list": "Deleted a list",
    "create_steps": "Added steps",
    "edit_steps": "Updated steps",
    "delete_steps": "Deleted steps",
    "create_note": "Added a note",
    "edit_note": "Updated a note",
    "delete_note": "Deleted a note",
    "create_comparison": "Added a comparison",
    "edit_comparison": "Updated a comparison",
    "delete_comparison": "Deleted a comparison",
    "practice_formula": "Practised a formula",
    "formula_reconstruction": "Practised a formula",
    "practice_definition_review": "Practised a definition",
    "practice_definition_match": "Practised a definition",
    "practice_definition_term_match": "Practised a definition",
    "practice_step_review": "Practised steps",
    "practice_comparison_review": "Practised a comparison",
    "review_formula": "Practised a formula",
    "review_definition": "Practised a definition",
    "review_list": "Practised a list",
    "random_note_review": "Reviewed a note",
    "calendar": "Updated Exams & Assessments",
    "subject_detail": "Updated a subject",
    "submit_support_query": "Sent a support request",
    "download_subject_summary": "Exported a subject summary",
    "definition_pdf_lab": "Used Auto Summarize",
}


class UserActivityMiddleware:
    """Record a small, useful history of student activity for the admin."""

    page_view_cooldown_seconds = 10 * 60

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        self._record_activity(request, response)
        return response

    @staticmethod
    def _route_name(request):
        try:
            return resolve(request.path_info).url_name
        except Resolver404:
            return None

    @staticmethod
    def _is_trackable_user(request):
        return (
            is_activity_customer(getattr(request, "user", None))
            and not request.path_info.startswith(("/admin/", "/static/", "/media/"))
        )

    def _record_activity(self, request, response):
        if response.status_code >= 400 or not self._is_trackable_user(request):
            return

        route_name = self._route_name(request)
        if not route_name:
            return

        activity_type = None
        label = None
        if request.method == "GET":
            label = PAGE_ACTIVITY_LABELS.get(route_name)
            activity_type = UserActivity.ActivityType.PAGE_VIEW
            if label is None:
                label = STUDY_ACTIVITY_LABELS.get(route_name)
                activity_type = UserActivity.ActivityType.STUDY_ACTION
        elif request.method == "POST":
            label = STUDY_ACTIVITY_LABELS.get(route_name)
            activity_type = UserActivity.ActivityType.STUDY_ACTION

        browsed_page = (
            request.method in ("GET", "POST")
            and 200 <= response.status_code < 300
            and response.get("Content-Type", "").startswith("text/html")
        )
        if label or browsed_page:
            record_visit(request.user)

        if not label:
            return

        if (
            activity_type == UserActivity.ActivityType.PAGE_VIEW
            and not self._allow_page_view(request)
        ):
            return

        try:
            UserActivity.objects.create(
                user_id=request.user.pk,
                activity_type=activity_type,
                label=label,
                # Do not keep query parameters or form contents in this log.
                path=request.path_info[:255],
            )
        except DatabaseError:
            # The timeline is informative only; it must not break a student's
            # learning session if a migration is still being applied.
            return

    def _allow_page_view(self, request):
        """Avoid filling the timeline when the same page is refreshed often."""
        try:
            recent = request.session.get("_recent_activity_pages", {})
            if not isinstance(recent, dict):
                recent = {}

            now = timezone.now().timestamp()
            recent = {
                key: value
                for key, value in recent.items()
                if isinstance(value, (int, float))
                and now - value < 24 * 60 * 60
            }
            page_key = request.path_info[:255]
            last_seen = recent.get(page_key)
            if (
                isinstance(last_seen, (int, float))
                and now - last_seen < self.page_view_cooldown_seconds
            ):
                return False

            recent[page_key] = now
            request.session["_recent_activity_pages"] = recent
            request.session.modified = True
        except (AttributeError, DatabaseError):
            # A missing session should not prevent a useful activity record.
            pass

        return True


class WorkspaceSessionPersistenceMiddleware:
    """
    Bridge the existing session-based views to persistent database records.

    StudyProfile and Subject are the source of truth. The session remains a
    compatibility layer while the older views are progressively simplified.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def process_view(self, request, view_func, view_args, view_kwargs):
        from .subject_access import frozen_subject_response

        return frozen_subject_response(request, view_func, view_kwargs)

    def __call__(self, request):
        was_authenticated = request.user.is_authenticated

        if was_authenticated:
            self._restore_workspace(request)

            # Persist before LogoutView securely flushes the session.
            self._save_workspace(request)

        response = self.get_response(request)

        # LoginView changes request.user during the request. Only a newly
        # authenticated request needs restoring here; restoring a normal POST
        # would overwrite the edits that its view just placed in the session.
        if request.user.is_authenticated:
            if not was_authenticated:
                self._restore_workspace(request)

            self._save_workspace(request)

        return response

    @staticmethod
    def _parse_integer(value, minimum, maximum):
        try:
            parsed_value = int(value)
        except (TypeError, ValueError):
            return None

        if minimum <= parsed_value <= maximum:
            return parsed_value

        return None

    @staticmethod
    def _parse_date(value):
        if isinstance(value, datetime):
            return value.date()

        if isinstance(value, date):
            return value

        if not value:
            return None

        try:
            return date.fromisoformat(str(value)[:10])
        except (TypeError, ValueError):
            return None

    @classmethod
    def _restore_workspace(cls, request):
        from .entitlements import get_subject_limit
        from dashboard.models import StudyProfile
        from exams.sync import refresh_subject_exam_dates
        from learning.models import Subject

        profile_record = StudyProfile.objects.filter(
            user=request.user
        ).first()
        database_subjects = list(
            Subject.objects.filter(user=request.user).order_by(
                "created",
                "id",
            )
        )
        limit = get_subject_limit(request.user)
        request.frozen_subjects = database_subjects[limit:] if limit is not None else []
        if limit is not None:
            database_subjects = database_subjects[:limit]
        refresh_subject_exam_dates(database_subjects)
        session_changed = False

        if profile_record is not None:
            restored_profile = {
                "workspace_name": profile_record.workspace_name,
                "target_grade": (
                    profile_record.target_grade
                    if profile_record.target_grade is not None
                    else ""
                ),
                "study_hours": (
                    profile_record.study_hours
                    if profile_record.study_hours is not None
                    else ""
                ),
                "subject_count": max(
                    profile_record.subject_count,
                    len(database_subjects),
                ),
            }

            if request.session.get("onboarding_profile") != restored_profile:
                request.session["onboarding_profile"] = restored_profile
                session_changed = True
        elif (
            database_subjects
            and "onboarding_profile" not in request.session
        ):
            request.session["onboarding_profile"] = {
                "workspace_name": "My studies",
                "target_grade": "",
                "study_hours": "",
                "subject_count": len(database_subjects),
            }
            session_changed = True

        session_subjects = [
            {
                "name": subject.name,
                "target_grade": (
                    subject.target_grade
                    if subject.target_grade is not None
                    else ""
                ),
                "exam_date": (
                    subject.exam_date.isoformat()
                    if subject.exam_date is not None
                    else ""
                ),
                "definitions": [],
                "formulas": [],
                "database_id": subject.id,
            }
            for subject in database_subjects
        ]

        planned_count = len(session_subjects)

        if profile_record is not None:
            planned_count = max(
                planned_count,
                profile_record.subject_count,
            )

        if limit is not None:
            planned_count = min(planned_count, limit)

        while len(session_subjects) < planned_count:
            session_subjects.append(
                {
                    "name": "",
                    "target_grade": "",
                    "exam_date": "",
                    "definitions": [],
                    "formulas": [],
                    "database_id": None,
                }
            )

        if profile_record is not None or database_subjects:
            if request.session.get("onboarding_subjects") != session_subjects:
                request.session["onboarding_subjects"] = session_subjects
                session_changed = True

        if profile_record is not None:
            restored_complete = profile_record.onboarding_complete

            if (
                request.session.get("onboarding_complete")
                != restored_complete
            ):
                request.session["onboarding_complete"] = restored_complete
                session_changed = True
        elif (
            database_subjects
            and "onboarding_complete" not in request.session
        ):
            request.session["onboarding_complete"] = True
            session_changed = True

        subjects = request.session.get("onboarding_subjects")
        profile = request.session.get("onboarding_profile")

        if isinstance(subjects, list) and isinstance(profile, dict):
            subject_count = len(subjects)

            if profile.get("subject_count") != subject_count:
                profile = deepcopy(profile)
                profile["subject_count"] = subject_count
                request.session["onboarding_profile"] = profile
                session_changed = True

        if session_changed:
            request.session.modified = True

    @classmethod
    def _save_workspace(cls, request):
        from .entitlements import accessible_subjects, get_subject_limit
        from dashboard.models import StudyProfile
        from learning.models import Subject

        profile_data = request.session.get("onboarding_profile")
        subject_entries = request.session.get("onboarding_subjects")
        onboarding_complete = bool(
            request.session.get("onboarding_complete", False)
        )

        if not isinstance(profile_data, dict):
            profile_data = None

        if not isinstance(subject_entries, list):
            subject_entries = None

        if profile_data is None and subject_entries is None:
            return

        subject_count = (
            len(subject_entries)
            if subject_entries is not None
            else cls._parse_integer(
                profile_data.get("subject_count"),
                0,
                2147483647,
            ) or 0
        )
        # A lower plan hides surplus subjects from the compatibility session,
        # but must not erase the persistent workspace's saved subject count.
        subject_count = max(subject_count, Subject.objects.filter(user=request.user).count())

        if profile_data is not None:
            profile_record, created = StudyProfile.objects.get_or_create(
                user=request.user
            )
            profile_values = {
                "workspace_name": str(
                    profile_data.get("workspace_name", "")
                ).strip()[:150],
                "target_grade": cls._parse_integer(
                    profile_data.get("target_grade"),
                    0,
                    100,
                ),
                "study_hours": cls._parse_integer(
                    profile_data.get("study_hours"),
                    1,
                    168,
                ),
                "subject_count": subject_count,
                "onboarding_complete": onboarding_complete,
            }
            profile_changed = created

            for field_name, field_value in profile_values.items():
                if getattr(profile_record, field_name) != field_value:
                    setattr(profile_record, field_name, field_value)
                    profile_changed = True

            if profile_changed:
                profile_record.save()

        if subject_entries is None:
            return

        session_changed = False

        limit = get_subject_limit(request.user)
        allowed_ids = set(accessible_subjects(request.user).values_list("pk", flat=True))
        for index, entry in enumerate(subject_entries):
            if limit is not None and index >= limit:
                continue
            if not isinstance(entry, dict):
                continue

            subject_name = str(entry.get("name", "")).strip()[:100]

            if not subject_name:
                continue

            subject = None
            database_id = entry.get("database_id")

            try:
                database_id = int(database_id)
            except (TypeError, ValueError):
                database_id = None

            if database_id is not None:
                subject = Subject.objects.filter(
                    pk=database_id,
                    user=request.user,
                ).first()

            if subject is None:
                subject = Subject.objects.filter(
                    user=request.user,
                    name=subject_name,
                ).order_by("created", "id").first()

            if subject is not None and subject.pk not in allowed_ids:
                continue

            if subject is None:
                from django.contrib.auth import get_user_model
                from django.db import transaction
                from .entitlements import can_create_subject

                with transaction.atomic():
                    account = get_user_model().objects.select_for_update().get(pk=request.user.pk)
                    # Recheck after locking: session persistence must not bypass quotas.
                    if not can_create_subject(account):
                        continue
                    subject = Subject.objects.create(user=account, name=subject_name)
                    allowed_ids.add(subject.pk)

            target_grade = cls._parse_integer(
                entry.get("target_grade"),
                0,
                100,
            )
            exam_date = cls._parse_date(entry.get("exam_date"))
            subject_changed = False

            if subject.name != subject_name:
                subject.name = subject_name
                subject_changed = True

            if subject.target_grade != target_grade:
                subject.target_grade = target_grade
                subject_changed = True

            if subject.exam_date != exam_date:
                subject.exam_date = exam_date
                subject_changed = True

            if subject_changed:
                subject.save()

            if entry.get("database_id") != subject.id:
                updated_entry = deepcopy(entry)
                updated_entry["database_id"] = subject.id
                subject_entries[index] = updated_entry
                session_changed = True

        if session_changed:
            request.session["onboarding_subjects"] = subject_entries
            request.session.modified = True
