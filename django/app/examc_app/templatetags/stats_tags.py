from typing import Literal

from django import template
from django.db.models import Sum

from examc_app.models import (
    Exam,
    Question,
    Scale,
    ScaleDistribution,
    ScaleStatistic,
    Student,
)
from examc_app.services.statistics import queries

register = template.Library()


# Scale statistics

@register.filter
def get_scale_stats(exam_pk: int, scale_name: str):
    return ScaleStatistic.objects.get(exam__pk=exam_pk, scale__name=scale_name)


@register.filter
def filter_scales_stats_by_scale(scales_stats, scale_name: str):
    return scales_stats.filter(scale__name=scale_name)


@register.filter
def section_stats(exam: Exam, scale: Scale):
    return queries.section_stats(exam, scale)


# Sections

@register.filter
def get_section_students_count(exam: Exam, section: str):
    return Student.objects.filter(exam=exam, section=section).count()


@register.filter
def get_sections_by_overall_exam(exam: Exam):
    return (
        Student.objects.filter(present=True, exam__in=exam.common_exams.all())
        .order_by().values('section').distinct().order_by('section')
    )


# Common vs individual

@register.filter
def get_com_vs_ind_stats_by_exam(overall_exam: Exam, scale: Scale):
    return queries.com_vs_ind_stats_by_exam(overall_exam, scale)


@register.filter
def get_com_vs_ind_stats_by_section(overall_exam: Exam, scale: Scale):
    return queries.com_vs_ind_stats_by_section(overall_exam, scale)


# Questions

@register.filter
def get_open_question_stats_by_quarter(question: Question):
    return queries.open_question_stats_by_quarter(question)


# Achievement: students with a grade of at least 4 (positive) or below 4 (negative)

ACHIEVEMENT_GRADE = 4
AchievementVariant = Literal["positive", "negative"]


def _achievement_count(scale_stat: ScaleStatistic, variant: AchievementVariant) -> int:
    """Number of students who achieved (positive) or didn't (negative)."""
    grade_filter: dict[str, int] = (
        {"grade__gte": ACHIEVEMENT_GRADE} if variant == "positive" else {"grade__lt": ACHIEVEMENT_GRADE}
    )
    total: int | None = (
        ScaleDistribution.objects
        .filter(scale_statistic=scale_stat, **grade_filter)
        .aggregate(total=Sum("quantity"))["total"]
    )
    return total or 0


def _achievement_display(scale_stat: ScaleStatistic, variant: AchievementVariant) -> str:
    """The count with its share of the students, e.g. "12 (60.0%)"."""
    count = _achievement_count(scale_stat, variant)
    if not count:
        return "0"

    total: int | None
    if scale_stat.section == "global":
        total = scale_stat.exam.present_students
    else:
        total = (
            ScaleDistribution.objects
            .filter(scale_statistic=scale_stat)
            .aggregate(total=Sum("quantity"))["total"]
        )

    if not total:  # avoid dividing by zero / None
        return str(count)

    percent = round(100 * count / total, 2)
    return f"{count} ({percent}%)"


@register.filter
def achievement(scale_stat: ScaleStatistic) -> str:
    return _achievement_display(scale_stat, "positive")


@register.filter
def non_achievement(scale_stat: ScaleStatistic) -> str:
    return _achievement_display(scale_stat, "negative")


@register.filter
def achievement_count(scale_stat: ScaleStatistic) -> int:
    return _achievement_count(scale_stat, "positive")


@register.filter
def non_achievement_count(scale_stat: ScaleStatistic) -> int:
    return _achievement_count(scale_stat, "negative")
