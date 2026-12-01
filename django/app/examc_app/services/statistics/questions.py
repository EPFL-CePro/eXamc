"""Computed statistics of an exam's questions."""
from typing import TypedDict

from django.db.models import Count, FloatField
from django.db.models.functions import Cast

from examc_app.models import Exam, Question, Student, StudentQuestionAnswer


class QuestionStats(TypedDict):
    question: Question
    exam_list: list


def get_questions_stats_by_exam(exam: Exam) -> list[QuestionStats]:
    """
    A common exam's common questions, each with its answers in every exam of the group: the exam's
    code, its sections, and the share of its present students per answer ("NA" for no answer or
    several answers to a single-answer question).
    """
    question_stat_list: list[QuestionStats] = []

    com_questions = Question.objects.filter(removed_from_common=False, common=True, exam=exam)

    for question in com_questions:
        question_stat: QuestionStats = {
            'question': question,
            'exam_list': []
        }

        for comex in exam.common_exams.all():
            exam_dict = {
                'exam': comex.code.replace('(', '').replace(')', '').replace('-', '')
            }

            section_list = Student.objects.filter(present=True, exam=comex).values_list('section',
                                                                                        flat=True).order_by().distinct()
            exam_dict.update({'sections': section_list})

            present_students = comex.present_students if comex.present_students > 0 else 1
            answer_list = StudentQuestionAnswer.objects.filter(student__exam=comex, student__present=True,
                                                               question__code=question.code).values('ticked').order_by(
                'ticked').annotate(percent=Cast(100 / present_students * Count('ticked'), FloatField()))

            na_answers = 0
            new_answer_list = []
            for answer in answer_list.iterator():
                answer_ticked = answer.get('ticked')
                answer_percent = answer.get('percent')

                if not answer_ticked or (question.question_type == 1 and len(answer_ticked) > 1):
                    na_answers += comex.present_students * answer_percent / 100
                else:
                    new_answer_list.append({
                        'ticked': answer_ticked,
                        'percent': answer_percent
                    })

            na_answers = na_answers if na_answers > 0 else 1
            new_answer_list.append({'ticked': 'NA', 'percent': 100 / present_students * na_answers})

            exam_dict.update({'answers': new_answer_list})

            question_stat["exam_list"].append(exam_dict)

        question_stat_list.append(question_stat)

    return question_stat_list
