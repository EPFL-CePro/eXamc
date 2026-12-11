# Preparation forms
from decimal import Decimal
from typing import ClassVar

from django import forms
from django.core.exceptions import ValidationError
from django.forms import BaseModelFormSet, modelformset_factory

from examc_app.forms.general import ExamcSelect, InlineRadioSelect, SwitchWidget
from examc_app.models import (
    Exam,
    PrepQuestion,
    PrepQuestionAnswer,
    PrepScoringFormula,
    PrepSection,
    QuestionType,
    Semester,
)


class CreateExamProjectForm(forms.Form):
    course = forms.ChoiceField(
        label="Course",
        choices=[],
        # The search matches the code, the name and the teachers: they're all in the label
        widget=ExamcSelect(
            placeholder="Search a course...", empty_text="No course found"
        ),
        required=True,
    )

    semester = forms.ChoiceField(
        label="Semester",
        choices=[],
        widget=InlineRadioSelect,
        required=True,
    )

    date = forms.DateField(
        label="Date",
        widget=forms.DateInput(
            format="%d-%m-%Y",
            attrs={"id": "dateAndTime", "type": "date", "class": "form-control"},
        ),
        required=True,
    )

    def __init__(self, *args, courses, teacher_names_by_course, **kwargs):
        super().__init__(*args, **kwargs)

        self.errors_list = []

        self.courses_by_code = {course["coursCode"]: course for course in courses}
        self.teachers_by_course = teacher_names_by_course

        courses_choices = []

        for course in courses:
            code = course["coursCode"]
            label = f"{code} - {course['coursNomFr']}"

            course_teachers = teacher_names_by_course.get(code, [])
            if course_teachers:
                label += f" ({', '.join(t['name'] for t in course_teachers)})"

            courses_choices.append((code, label))

        # populate the course field + error mgmt
        self.fields["course"].choices = courses_choices

        if len(courses_choices) == 0:
            self.errors_list.append(
                "No courses are available. Please create a course first."
            )

        # populate the semester field + error mgmt
        self.fields["semester"].choices = [
            (semester.pk, semester.code) for semester in Semester.objects.all()
        ]

        if len(self.fields["semester"].choices) == 0:
            self.errors_list.append(
                "No semesters are available. Please create a semester first."
            )

    def clean(self):
        cleaned_data = super().clean()

        course_code = cleaned_data.get("course")
        date = cleaned_data.get("date")

        if not course_code or not date:
            return cleaned_data

        if Exam.objects.filter(code=course_code, date=date).exists():
            raise ValidationError("An exam for this course and date already exists.")

        return cleaned_data


class ExamFirstPageForm(forms.ModelForm):
    class Meta:
        model = Exam
        fields: ClassVar = ["first_page_text"]
        widgets: ClassVar = {
            "first_page_text": forms.Textarea(attrs={"class": "markdown-editor","rows":12}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_page_text"].required = False


class PrepSectionForm(forms.ModelForm):
    class Meta:
        model = PrepSection
        fields: ClassVar = [
            "title",
            "section_text",
            "position",
            "random_questions",
            "start_on_new_page",
        ]
        widgets: ClassVar = {
            "section_text": forms.Textarea(
                attrs={"class": "markdown-editor", "rows": 5}
            ),
            "position": forms.HiddenInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["title"].widget.attrs.update(
            {
                "class": "form-control",
                "style": "min-width:300px",
            }
        )
        self.fields["random_questions"] = forms.BooleanField(
            label="Randomized questions", widget=SwitchWidget(), required=False
        )
        self.fields["start_on_new_page"] = forms.BooleanField(
            label="Start on a new page", widget=SwitchWidget(), required=False
        )


class PrepQuestionForm(forms.ModelForm):
    class Meta:
        model = PrepQuestion
        fields: ClassVar = [
            "title",
            "question_type",
            "question_text",
            "position",
            "max_points",
            "random_answers",
            "point_increment",
        ]
        widgets: ClassVar = {
            "question_text": forms.Textarea(
                attrs={"class": "markdown-editor", "rows": 12}
            ),
            "position": forms.HiddenInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["title"].widget.attrs.update(
            {
                "class": "form-control",
                "style": "min-width:300px",
            }
        )
        self.fields["question_type"].widget.attrs.update(
            {
                "class": "form-control",
                "style": "width:250px",
            }
        )
        self.fields["max_points"] = forms.DecimalField(
            widget=forms.NumberInput(
                attrs={"class": "form-control", "style": "width:100px", "step": "0.5"}
            ),
            decimal_places=2,
            required=False,
            min_value=0,
        )
        self.fields["point_increment"].widget.attrs.update(
            {
                "class": "form-control",
                "style": "width:100px",
            }
        )
        self.fields["random_answers"] = forms.BooleanField(
            label="Randomized answers", widget=SwitchWidget(), required=False
        )

    def clean_max_points(self):
        value = self.cleaned_data.get("max_points")

        if value is None:
            return value

        if value % Decimal("0.5") != 0:
            raise ValidationError("Value must be in increments of 0.5")

        return value

    def clean(self):
        cleaned_data = super().clean()

        # The points of an open question are given by steps (see update_open_answers): its maximum is a whole number
        # of steps. Checked here, otherwise the question is saved and the steps cannot be created.
        question_type = cleaned_data.get("question_type")
        if question_type is None or question_type.code != "OPEN":
            return cleaned_data

        if "point_increment" in cleaned_data and not cleaned_data["point_increment"]:
            self.add_error("point_increment", "Choose the point increment.")
        if "max_points" in cleaned_data and cleaned_data["max_points"] is None:
            self.add_error("max_points", "Give the maximum points.")

        max_points = cleaned_data.get("max_points")
        increment = cleaned_data.get("point_increment")
        if (
            max_points is not None
            and increment
            and max_points % Decimal(increment) != 0
        ):
            self.add_error(
                "max_points",
                f"The maximum points must be a multiple of the point increment ({increment}).",
            )

        return cleaned_data


class CreatePrepQuestionForm(forms.Form):
    section_pk = forms.IntegerField(widget=forms.HiddenInput())
    question_type = forms.ModelChoiceField(
        queryset=QuestionType.objects.all(),
        to_field_name="code",
        widget=forms.Select(attrs={"class": "form-control"}),
    )
    title = forms.CharField(
        max_length=500,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    nb_answers = forms.IntegerField(
        required=False,
        min_value=2,
        initial=4,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )


class PrepQuestionAnswerForm(forms.ModelForm):
    class Meta:
        model = PrepQuestionAnswer
        fields: ClassVar = [
            "title",
            "answer_text",
            "is_correct",
            "position",
            "box_type",
            "box_height_mm",
        ]
        widgets: ClassVar = {
            "answer_text": forms.Textarea(
                attrs={"class": "markdown-editor", "rows": 1}
            ),
            "position": forms.HiddenInput(),
            "box_type": forms.Select(
                attrs={"class": "form-control", "min-width": "100px"}
            ),
            "box_height_mm": forms.NumberInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["title"].widget.attrs.update(
            {
                "class": "form-control",
                "style": "min-width:300px",
            }
        )
        self.fields["is_correct"] = forms.BooleanField(
            label="Correct", widget=SwitchWidget(), required=False
        )

    def clean_box_type(self):
        # No box type (points of an open question) is stored as NULL, never as ""
        return self.cleaned_data["box_type"] or None


PrepQuestionAnswerFormSet = modelformset_factory(
    PrepQuestionAnswer, form=PrepQuestionAnswerForm, extra=0
)


def get_existing_question_type_ids(
    exam_pk,
    scope,
    prep_section=None,
    prep_question=None,
    prep_answer=None,
    exclude_pk=None,
):
    qs = PrepScoringFormula.objects.filter(exam_id=exam_pk)

    if scope == "exam":
        qs = qs.filter(
            prep_section__isnull=True,
            prep_question__isnull=True,
            prep_answer__isnull=True,
        )
    elif scope == "section":
        qs = qs.filter(
            prep_section_id=prep_section,
            prep_question__isnull=True,
            prep_answer__isnull=True,
        )
    elif scope == "question":
        qs = qs.filter(
            prep_question_id=prep_question,
            prep_answer__isnull=True,
        )
    elif scope == "answer":
        qs = qs.filter(
            prep_answer_id=prep_answer,
        )

    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)

    return list(qs.values_list("question_type_id", flat=True))


# Question types (QuestionType.code) that a scoring formula can be given to
SCORED_QUESTION_TYPES = ("SCQ", "MCQ", "TF")
FORMULA_FORBIDDEN_CHARACTERS = "%\\{}#"


class PrepScoringFormulaForm(forms.ModelForm):
    class Meta:
        model = PrepScoringFormula
        fields: ClassVar = ["formula", "question_type"]
        widgets: ClassVar = {
            "formula": forms.TextInput(attrs={"class": "form-control"}),
            "question_type": forms.Select(
                attrs={
                    "class": "form-control",
                    "style": "min-width:200px",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        self.scope = kwargs.pop("scope", None)
        self.exam_pk = kwargs.pop("exam_pk", None)
        self.prep_section = kwargs.pop("prep_section", None)
        self.prep_question = kwargs.pop("prep_question", None)
        self.prep_answer = kwargs.pop("prep_answer", None)

        super().__init__(*args, **kwargs)

        if self.scope in ["exam", "section"]:
            self.fields["question_type"].required = True
        else:
            self.fields["question_type"].required = False

        self._filter_question_type_choices()

    def _filter_question_type_choices(self):
        # The open questions are scored by their corrector boxes, not by a formula
        qs = QuestionType.objects.filter(code__in=SCORED_QUESTION_TYPES)

        existing_qt_ids = get_existing_question_type_ids(
            exam_pk=self.exam_pk,
            scope=self.scope,
            prep_section=self.prep_section,
            prep_question=self.prep_question,
            prep_answer=self.prep_answer,
            exclude_pk=self.instance.pk if self.instance and self.instance.pk else None,
        )

        qs = qs.exclude(pk__in=existing_qt_ids)

        if self.instance and self.instance.pk and self.instance.question_type_id:
            qs = (
                QuestionType.objects.filter(pk=self.instance.question_type_id) | qs
            ).distinct()

        self.fields["question_type"].queryset = qs.distinct().order_by("pk")
        self.fields["question_type"].empty_label = "Choose a question type"

    def clean_formula(self):
        formula = (self.cleaned_data.get("formula") or "").strip()
        # Written as is in \bareme{...} (see preparation_latex_functions): these characters would break the LaTeX
        forbidden = sorted({c for c in formula if c in FORMULA_FORBIDDEN_CHARACTERS})
        if forbidden:
            raise forms.ValidationError(
                f"These characters are not allowed: {' '.join(forbidden)}"
            )
        return formula

    def clean(self):
        cleaned_data = super().clean()
        question_type = cleaned_data.get("question_type")

        if self.scope in ["exam", "section"] and not question_type:
            self.add_error("question_type", "This field is required.")
            return cleaned_data

        if not question_type:
            return cleaned_data

        existing_qt_ids = get_existing_question_type_ids(
            exam_pk=self.exam_pk,
            scope=self.scope,
            prep_section=self.prep_section,
            prep_question=self.prep_question,
            prep_answer=self.prep_answer,
            exclude_pk=self.instance.pk if self.instance and self.instance.pk else None,
        )

        if question_type.pk in existing_qt_ids:
            self.add_error(
                "question_type",
                "A scoring formula already exists for this question type at this level.",
            )

        return cleaned_data


class BasePrepScoringFormulaFormSet(BaseModelFormSet):
    def clean(self):
        super().clean()

        seen = set()

        for form in self.forms:
            if not hasattr(form, "cleaned_data"):
                continue
            if not form.cleaned_data:
                continue
            if form.cleaned_data.get("DELETE"):
                continue

            question_type = form.cleaned_data.get("question_type")
            formula = form.cleaned_data.get("formula")

            if not question_type or not formula:
                continue

            key = question_type.pk
            if key in seen:
                form.add_error(
                    "question_type",
                    "This question type is already used in another row.",
                )
            seen.add(key)


PrepScoringFormulaFormSet = modelformset_factory(
    PrepScoringFormula,
    form=PrepScoringFormulaForm,
    formset=BasePrepScoringFormulaFormSet,
    extra=0,
)
