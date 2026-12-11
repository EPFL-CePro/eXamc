from datetime import date

from django.test import TestCase

from examc_app.models import (
    AcademicYear,
    Exam,
    Question,
    QuestionType,
    Semester,
    Student,
    StudentQuestionAnswer,
)
from examc_app.services.statistics.questions import get_questions_stats_by_exam


class QuestionsStatsByExamTestCase(TestCase):
    def setUp(self):
        year = AcademicYear.objects.create(code="2025-2026", name="2025-2026")
        semester = Semester.objects.create(code=1, name="Autumn")
        self.overall = Exam.objects.create(
            code="000-COMMON", name="Common", semester=semester, year=year, date=date(2026, 1, 20), overall=True,
        )
        self.exam = Exam.objects.create(
            code="MATH-101", name="Math", semester=semester, year=year, date=date(2026, 1, 20),
        )
        self.overall.common_exams.add(self.exam)
        self.scq = QuestionType.objects.create(code="SCQ", name="Single choice")
        self.mcq = QuestionType.objects.create(code="MCQ", name="Multiple choice")

    def add_question(self, question_type):
        Question.objects.create(code="Q1", common=True, question_type=question_type, exam=self.overall)
        return Question.objects.create(code="Q1", common=True, question_type=question_type, exam=self.exam)

    def add_students(self, question, tickeds):
        """One present student per ticked value; None: a present student without an answer row."""
        for index, ticked in enumerate(tickeds):
            student = Student.objects.create(
                exam=self.exam, copie_no=str(index + 1), name=f"S{index}", section="MA", present=True,
            )
            if ticked is not None:
                StudentQuestionAnswer.objects.create(student=student, question=question, ticked=ticked)

    def answers(self):
        stats = get_questions_stats_by_exam(self.overall)
        return {
            answer["ticked"]: (answer["students"], round(answer["percent"], 1))
            for answer in stats[0]["exam_list"][0]["answers"]
        }

    def test_blank_missing_and_several_answers_are_na_on_single_answer_questions(self):
        question = self.add_question(self.scq)
        # A, A, B, blank, no answer row, several boxes
        self.add_students(question, ["A", "A", "B", "", None, "AB"])

        self.assertEqual(self.answers(), {"A": (2, 33.3), "B": (1, 16.7), "NA": (3, 50.0)})

    def test_answers_nobody_ticked_are_shown_at_zero(self):
        question = self.add_question(self.scq)
        # Nobody ticked B: it's between A and D, so it's a box of the question
        self.add_students(question, ["A", "C", "D"])

        self.assertEqual(
            self.answers(),
            {"A": (1, 33.3), "B": (0, 0.0), "C": (1, 33.3), "D": (1, 33.3), "NA": (0, 0.0)},
        )

    def test_boxes_after_the_last_ticked_come_from_the_number_of_answers(self):
        question = self.add_question(self.scq)
        Question.objects.filter(code="Q1").update(nb_answers=5)
        self.add_students(question, ["A", "B"])

        self.assertEqual(list(self.answers()), ["A", "B", "C", "D", "E", "NA"])

    def test_several_answers_are_an_answer_on_multiple_answer_questions(self):
        question = self.add_question(self.mcq)
        self.add_students(question, ["AB", "A", ""])

        self.assertEqual(self.answers(), {"A": (1, 33.3), "B": (0, 0.0), "AB": (1, 33.3), "NA": (1, 33.3)})

    def test_no_na_when_everyone_answered(self):
        question = self.add_question(self.scq)
        self.add_students(question, ["A", "B"])

        self.assertEqual(self.answers()["NA"], (0, 0.0))
