"""Data of the questions statistics page's charts, drawn by its script (src/views/res_and_stats/questions_statistics)."""
from typing import Any, TypedDict

from django.db.models import QuerySet

from examc_app.models import Exam, Question
from examc_app.services.statistics.queries import open_question_stats_by_quarter
from examc_app.services.statistics.questions import QuestionStats

# Above this many answer combinations, a closed-ended question's chart would be unreadable: it isn't drawn.
MAX_CHARTED_ANSWER_COMBINATIONS = 10


class OpenQuestionChartQuarter(TypedDict):
    maxPoints: float
    students: int


class OpenQuestionChart(TypedDict):
    canvasId: str
    quarters: list[OpenQuestionChartQuarter]


class ClosedEndedQuestionChart(TypedDict):
    canvasId: str
    labels: list[str]
    rates: list[float | int]
    quantities: list[int]


class ByExamChart(TypedDict):
    canvasId: str
    labels: list[str]
    percents: list[float | int]
    students: list[int]


def questions_statistics_charts(
        exam: Exam, mcq_questions: QuerySet[Question],
        open_questions: QuerySet[Question],
        question_stats_by_exam: list[QuestionStats]
) -> dict[str, Any]:
    """
    Data of the questions statistics page's charts. Each chart names the canvas it's drawn in.
    """
    mcq_charts: list[ClosedEndedQuestionChart] = []

    for question in mcq_questions:
        stats = sorted(question.answerStatistics.all(), key=lambda stat: stat.answer)
        if len(stats) > MAX_CHARTED_ANSWER_COMBINATIONS:
            continue

        mcq_charts.append(ClosedEndedQuestionChart(
            canvasId=f"canvas-{question.pk}",
            labels=[stat.answer or "None" for stat in stats],
            rates=[float(stat.rate) for stat in stats],
            quantities=[stat.quantity for stat in stats],
        ))

    open_charts: list[OpenQuestionChart] = [
        OpenQuestionChart(
            canvasId=f"canvas-{question.pk}",
            quarters=[
                OpenQuestionChartQuarter(maxPoints=max_points, students=students)
                for _quarter, max_points, students in open_question_stats_by_quarter(question)
            ]
        )
        for question in open_questions
    ]

    by_exam_charts: list[ByExamChart] = [
        ByExamChart(
            canvasId=f"canvas-questionStatByExam{qstat['question'].pk}_{exam_stats['exam']}",
            labels=[answer["ticked"] for answer in exam_stats["answers"]],
            percents=[round(answer["percent"], 1) for answer in exam_stats["answers"]],
            students=[answer["students"] for answer in exam_stats["answers"]],
        )
        for qstat in question_stats_by_exam
        for exam_stats in qstat["exam_list"]
    ]

    return {
        "presentStudents": exam.present_students,
        "mcq": mcq_charts,
        "open": open_charts,
        "byExam": by_exam_charts,
    }
