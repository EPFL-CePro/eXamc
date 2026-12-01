"""Statistics queries, shared by the statistics templates' filters and the statistics charts' data."""
from django.db.models import FloatField, QuerySet, Sum
from django.db.models.functions import Cast

from examc_app.models import (
    AnswerStatistic,
    ComVsIndStatistic,
    Exam,
    Question,
    Scale,
    ScaleStatistic,
)


def section_stats(exam: Exam, scale: Scale) -> QuerySet[ScaleStatistic]:
    """The exam's statistics for a scale, one per section."""
    return (
        ScaleStatistic.objects
        .filter(exam=exam, scale=scale)
        .exclude(section__isnull=True)
        .exclude(section__exact='')
        .exclude(section__exact='GLOBAL')
        .order_by('scale__pk')
    )


def com_vs_ind_stats_by_exam(overall_exam: Exam, scale: Scale) -> QuerySet[ComVsIndStatistic]:
    """Common vs individual statistics of a common exam's exams, for a scale, by exam code."""
    return ComVsIndStatistic.objects.filter(
        exam__in=overall_exam.common_exams.all(), scale=scale, section=''
    ).order_by('exam__code')


def com_vs_ind_stats_by_section(overall_exam: Exam, scale: Scale) -> QuerySet[ComVsIndStatistic]:
    """Common vs individual statistics of a common exam's sections, for a scale, by section."""
    return (
        ComVsIndStatistic.objects.filter(exam=overall_exam, scale=scale)
        .exclude(section__isnull=True)
        .exclude(section__exact='')
        .order_by('section')
    )


def open_question_stats_by_quarter(question: Question) -> list[tuple[int, float, int]]:
    """
    How many students scored in each quarter of an open question's max points.

    :return: (quarter, its max points, number of students) for quarters 1 to 4. A score belongs to
        the first quarter whose max points it doesn't exceed.
    """
    quarter_points = question.max_points / 4
    answers = (
        AnswerStatistic.objects
        .filter(question=question)
        .annotate(answer_float=Cast('answer', FloatField()))
    )

    quarters = []
    for quarter in range(1, 5):
        in_quarter = answers.filter(answer_float__lte=quarter_points * quarter)
        if quarter > 1:
            in_quarter = in_quarter.filter(answer_float__gt=float(quarter_points * (quarter - 1)) + 0.00001)

        students = in_quarter.aggregate(total=Sum('quantity'))['total'] or 0
        quarters.append((quarter, float(quarter_points * quarter), students))

    return quarters
