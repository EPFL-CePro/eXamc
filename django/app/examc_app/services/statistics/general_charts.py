"""Data of the general statistics page's charts, drawn by its script (src/views/res_and_stats/general_statistics)."""
from collections.abc import Callable, Iterable
from typing import Any

from examc_app.models import ComVsIndStatistic, Exam, ScaleStatistic
from examc_app.services.statistics.queries import (
    com_vs_ind_stats_by_exam,
    com_vs_ind_stats_by_section,
    section_stats,
)


def _percent(quantity: int, total: int | None) -> float:
    """A quantity as a percentage of a total (0 when there is no total)."""
    return round(100 * quantity / total, 2) if total else 0.0


def _students_per_grade(stat: ScaleStatistic, total: int | None = None) -> list[float]:
    """A statistic's number of students per grade, or their percentage of a total when given."""
    quantities = [distribution.quantity for distribution in stat.scaleDistributions.all()]
    if total is None:
        return [float(quantity) for quantity in quantities]
    return [_percent(quantity, total) for quantity in quantities]


def _grades_line_chart(canvas_id: str, y_label: str, datasets: list[dict[str, Any]]) -> dict[str, Any]:
    return {"canvasId": canvas_id, "yLabel": y_label, "datasets": datasets}


def _com_vs_ind_chart(
        canvas_id: str, stats: Iterable[ComVsIndStatistic], label_of: Callable[[ComVsIndStatistic], str]
) -> dict[str, Any]:
    stats = list(stats)
    return {
        "canvasId": canvas_id,
        "labels": [label_of(stat) for stat in stats],
        "global": [float(stat.glob_avg_grade) for stat in stats],
        "common": [float(stat.com_avg_grade) for stat in stats],
        "individual": [float(stat.ind_avg_grade) for stat in stats],
    }


def general_statistics_charts(exam: Exam, grade_list: Iterable, correlation_list: Iterable) -> dict[str, Any]:
    """
    Data of every chart of the general statistics page, by canvas id. Charts whose canvas isn't on
    the page are skipped by the script.

    :param exam: The selected exam.
    :param grade_list: The grades, the x axis of the grades distributions.
    :param correlation_list: (exam, r, t, p, [(common points, individual points) per student]) per exam.
    """
    # Grades distribution of the exam itself: one line per scale
    lines = [_grades_line_chart("canvas", "Count", [
        {"label": stat.scale.name, "data": _students_per_grade(stat)}
        for stat in exam.scaleStatistics.all() if stat.section == "global"
    ])]
    com_vs_ind = []

    if exam.is_overall:
        common_exams = list(exam.common_exams.all())
        for scale in exam.scales.all():
            # One line per common exam, as a share of its present students
            lines.append(_grades_line_chart(f"canvas-byExam-{scale.pk}", "% normalized", [
                {"label": common_exam.code, "data": _students_per_grade(stat, common_exam.present_students)}
                for common_exam in common_exams
                for stat in common_exam.scaleStatistics.filter(scale__name=scale.name)
            ]))

            # One line per section, as a share of its students
            lines.append(_grades_line_chart(f"canvas-bySection-{scale.pk}", "% normalized", [
                {"label": stat.section, "data": _students_per_grade(stat, stat.section_nb_students)}
                for stat in section_stats(exam, scale)
            ]))

            com_vs_ind.append(_com_vs_ind_chart(
                f"canvas-comVsIndByExam-{scale.pk}", com_vs_ind_stats_by_exam(exam, scale),
                lambda stat: stat.exam.code,
            ))
            com_vs_ind.append(_com_vs_ind_chart(
                f"canvas-comVsIndBySection-{scale.pk}", com_vs_ind_stats_by_section(exam, scale),
                lambda stat: stat.section,
            ))

    return {
        "grades": list(grade_list),
        "lines": lines,
        "comVsInd": com_vs_ind,
        "correlation": [
            {
                "canvasId": f"canvas_correlation_{corr[0].pk}",
                "points": [{"x": float(point[0]), "y": float(point[1])} for point in corr[4]],
            }
            for corr in correlation_list
        ],
    }