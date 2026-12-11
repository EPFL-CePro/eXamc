from datetime import date

from django.test import TestCase

from examc_app.forms.review import ManagePagesGroupsForm, PagesGroupsFormSet
from examc_app.models import AcademicYear, Exam, PageMarkers, PagesGroup, Semester
from examc_app.utils.review_settings_guards import (
    exam_has_review_activity,
    locked_pages_group_ids,
    pages_group_has_review_activity,
)

QUESTIONS = [("Q1", "Q1"), ("Q2", "Q2"), ("Q3", "Q3")]


class PagesGroupsLockTestCase(TestCase):
    def setUp(self):
        self.exam = Exam.objects.create(
            code="TEST-EXAM",
            name="Test Exam",
            semester=Semester.objects.create(code=1, name="Autumn"),
            year=AcademicYear.objects.create(code="2025-2026", name="2025-2026"),
            date=date(2026, 1, 20),
        )
        self.reviewed = PagesGroup.objects.create(exam=self.exam, group_name="Q1", nb_pages=2)
        self.untouched = PagesGroup.objects.create(exam=self.exam, group_name="Q2", nb_pages=1)
        PageMarkers.objects.create(
            copie_no="0001",
            page_no="02",
            pages_group=self.reviewed,
            filename="dummy.jpg",
            markers='{"markers":[{"typeName":"FrameMarker"}]}',
            exam=self.exam,
            correctorBoxMarked=True,
        )

    def _post(self, **rows: dict) -> dict[str, str]:
        """Formset POST data for the exam's groups, in pk order; rows override fields by form index."""
        groups = list(PagesGroup.objects.filter(exam=self.exam).order_by("pk"))
        data = {
            "form-TOTAL_FORMS": str(len(groups)),
            "form-INITIAL_FORMS": str(len(groups)),
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
        }
        for i, group in enumerate(groups):
            fields = {"id": group.pk, "group_name": group.group_name, "nb_pages": group.nb_pages}
            fields.update(rows.get(f"form{i}", {}))
            data.update({f"form-{i}-{name}": str(value) for name, value in fields.items()})
        return data

    def _formset(self, data, questions=QUESTIONS):
        return PagesGroupsFormSet(
            data,
            queryset=PagesGroup.objects.filter(exam=self.exam).order_by("pk"),
            form_kwargs={
                "questions_choices": questions,
                "locked_pages_group_ids": locked_pages_group_ids(self.exam),
                "used_question_names": ["Q1", "Q2"],
            },
        )

    def test_locked_ids_are_the_reviewed_groups(self):
        self.assertEqual(locked_pages_group_ids(self.exam), {self.reviewed.pk})
        self.assertTrue(pages_group_has_review_activity(self.reviewed))
        self.assertFalse(pages_group_has_review_activity(self.untouched))
        self.assertTrue(exam_has_review_activity(self.exam))

    def test_locked_ids_use_one_query(self):
        PagesGroup.objects.create(exam=self.exam, group_name="Q3", nb_pages=1)
        with self.assertNumQueries(1):
            locked_pages_group_ids(self.exam)

    def test_only_the_reviewed_form_is_locked(self):
        formset = self._formset(None)
        locked = {form.instance.pk: form.locked for form in formset.forms}
        self.assertEqual(locked, {self.reviewed.pk: True, self.untouched.pk: False})
        # The formset's hidden "id" field stays enabled: it says which group each row is
        group_fields = ManagePagesGroupsForm.Meta.fields
        self.assertTrue(all(formset.forms[0].fields[name].disabled for name in group_fields))
        self.assertFalse(any(formset.forms[1].fields[name].disabled for name in group_fields))

    def test_locked_group_ignores_submitted_values(self):
        formset = self._formset(self._post(form0={"group_name": "Q3", "nb_pages": 9, "use_grading_scheme": "on"}))
        self.assertTrue(formset.is_valid(), formset.errors)
        locked_form = formset.forms[0]
        self.assertFalse(locked_form.has_changed())
        self.assertEqual(locked_form.cleaned_data["group_name"], "Q1")
        self.assertEqual(locked_form.cleaned_data["nb_pages"], 2)
        self.assertFalse(locked_form.cleaned_data["use_grading_scheme"])

    def test_unlocked_group_can_change(self):
        formset = self._formset(self._post(form1={"group_name": "Q3", "nb_pages": 4}))
        self.assertTrue(formset.is_valid(), formset.errors)
        self.assertTrue(formset.forms[1].has_changed())
        self.assertEqual(formset.forms[1].cleaned_data["group_name"], "Q3")

    def test_locked_group_whose_question_left_the_project_stays_valid(self):
        """Q1 is no longer an AMC question: the locked group keeps it, and the other groups can still be saved."""
        questions = [("Q2", "Q2"), ("Q3", "Q3")]
        formset = self._formset(self._post(form1={"nb_pages": 3}), questions=questions)
        self.assertTrue(formset.is_valid(), formset.errors)
        self.assertEqual(formset.forms[0].cleaned_data["group_name"], "Q1")
        self.assertEqual(formset.forms[1].cleaned_data["nb_pages"], 3)

    def test_unlocked_group_cannot_keep_a_question_that_left_the_project(self):
        form = ManagePagesGroupsForm(
            [("Q3", "Q3")],
            data={"group_name": "Q2", "nb_pages": 1},
            instance=self.untouched,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("group_name", form.errors)
