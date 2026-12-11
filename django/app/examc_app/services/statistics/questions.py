"""Computed statistics of an exam's questions."""
from typing import TypedDict

from django.db.models import Count

from examc_app.models import Exam, Question, Student, StudentQuestionAnswer


class QuestionStats(TypedDict):
    question: Question
    exam_list: list


# Question types answered with a single box: ticking several of them is an invalid answer
SINGLE_ANSWER_TYPES = ("SCQ", "TF")


def _possible_answers(nb_answers: int, seen: set[str], single_answer: bool) -> list[str]:
    """
    The answers a question's charts show, in order: every box from A to its last one, ticked or not (0% is worth
    showing), then on a multiple-answer question the combinations ticked in any exam of the group. The last box is
    the highest of the question's number of answers and of the letters ticked: an import counts only the boxes its
    students ticked.
    """
    letters = {ticked for ticked in seen if len(ticked) == 1 and "A" <= ticked <= "Z"}
    nb_boxes = max(
        [nb_answers, *(ord(letter) - ord("A") + 1 for letter in letters)]
    )
    boxes = [chr(ord("A") + index) for index in range(nb_boxes)]
    # Answers that aren't box letters (another notation): shown as they were ticked
    others = sorted(ticked for ticked in seen if len(ticked) == 1 and ticked not in boxes)
    combinations = [] if single_answer else sorted(ticked for ticked in seen if len(ticked) > 1)
    return [*boxes, *others, *combinations]


def get_questions_stats_by_exam(exam: Exam) -> list[QuestionStats]:
    """
    A common exam's common questions, each with its answers in every exam of the group: the exam's
    code, its sections, and the share of its present students per answer. Every exam shows the same
    answers, 0% included. Every present student is counted once: under the answer they ticked, or
    under "NA" when they ticked nothing, have no answer recorded, or ticked several boxes of a
    single-answer question.
    """
    question_stat_list: list[QuestionStats] = []

    com_questions = Question.objects.filter(
        removed_from_common=False, common=True, exam=exam
    ).select_related("question_type")
    common_exams = list(exam.common_exams.all())

    for question in com_questions:
        single_answer = bool(question.question_type and question.question_type.code in SINGLE_ANSWER_TYPES)

        # Students per valid answer, per exam
        counts_by_exam = []
        for comex in common_exams:
            present = Student.objects.filter(present=True, exam=comex)
            counts: dict[str, int] = {}
            for row in (
                StudentQuestionAnswer.objects
                .filter(student__exam=comex, student__present=True, question__code=question.code)
                .values('ticked').order_by('ticked').annotate(students=Count('pk'))
            ):
                ticked = (row['ticked'] or '').strip()
                # Blank, or several boxes of a single-answer question: counted under NA below
                if not ticked or (single_answer and len(ticked) > 1):
                    continue
                counts[ticked] = counts.get(ticked, 0) + row['students']
            counts_by_exam.append((comex, present, counts))

        # The same answers in every exam's chart, so they can be compared. The number of answers of the question in
        # any exam of the group: each import counts only the boxes its own students ticked
        nb_answers = max(
            Question.objects.filter(code=question.code, exam__in=[exam, *common_exams])
            .values_list('nb_answers', flat=True),
            default=0,
        )
        possible = _possible_answers(
            nb_answers or 0, {ticked for _, _, counts in counts_by_exam for ticked in counts}, single_answer
        )

        question_stat: QuestionStats = {
            'question': question,
            'exam_list': []
        }
        for comex, present, counts in counts_by_exam:
            present_count = present.count()
            answers = [{'ticked': ticked, 'students': counts.get(ticked, 0)} for ticked in possible]
            # The rest of the present students: no box ticked, no answer recorded, or several boxes
            answers.append({'ticked': 'NA', 'students': max(present_count - sum(counts.values()), 0)})
            for answer in answers:
                answer['percent'] = 100 * answer['students'] / present_count if present_count else 0

            question_stat["exam_list"].append({
                'exam': comex.code.replace('(', '').replace(')', '').replace('-', ''),
                'sections': present.values_list('section', flat=True).order_by().distinct(),
                'answers': answers,
            })

        question_stat_list.append(question_stat)

    return question_stat_list
