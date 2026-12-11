import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from examc_app.exceptions.amc import AmcDbManagerError
from examc_app.utils.amc_db_queries import AbstractAmcDbManager, AmcDbFile
from examc_app.utils.copy_numbers import decode_copy_no, encode_text_copy_id

logger = logging.getLogger(__name__)

#: layout_box.role of answer boxes (AMC's BOX_ROLE_ANSWER).
ROLE_ANSWER = 1


class AmcLayoutDbManager(AbstractAmcDbManager):
    """
    Access to AMC's layout.sqlite.

    In layout_box, `student` is the sheet number (the copy), and `question` references
    layout_question.question, whose `name` is the question's label in the LaTeX source.
    """

    def __init__(self, amc_data_path: str):
        super().__init__(amc_data_path, amc_db_file=AmcDbFile.LAYOUT)

    # ------------------------------------------------------------------
    # layout_page
    # ------------------------------------------------------------------
    def select_count_layout_pages(self) -> int:
        """Number of pages in the layout."""
        query_str = "SELECT COUNT(*) FROM layout_page"

        cursor = self._execute(query_str, error="Could not count the layout pages")

        row = cursor.fetchone()

        return row[0] if row else 0

    # ------------------------------------------------------------------
    # layout_question
    # ------------------------------------------------------------------
    def select_questions(self) -> list[dict[str, Any]]:
        """All the questions, with all their columns."""
        query_str = "SELECT * FROM layout_question ORDER BY question"

        cursor = self._execute(query_str, error="Could not read the questions")

        return self._rows_as_dicts(cursor)

    def get_question_number(self, copy_nr: int, question_name: str) -> int:
        """
        Position of a question in a copy, ordered by where its first answer box appears
        (page, then top to bottom, then left to right).
        :raise AmcDbManagerError: if the question isn't in this copy
        """
        query_str = """
            WITH firstpage AS (
              SELECT question, MIN(page) AS p
              FROM layout_box
              WHERE student = :copy AND role = :role
              GROUP BY question
            ),
            firstpos AS (
              SELECT b.question, f.p, MIN(b.ymin) AS y0, MIN(b.xmin) AS x0
              FROM layout_box b
              JOIN firstpage f ON f.question = b.question AND f.p = b.page
              WHERE b.student = :copy AND b.role = :role
              GROUP BY b.question, f.p
            ),
            ordered AS (
              SELECT question, ROW_NUMBER() OVER (ORDER BY p, y0, x0) AS qnum
              FROM firstpos
            )
            SELECT o.qnum
            FROM ordered o
            JOIN layout_question q ON q.question = o.question
            WHERE q.name = :name
        """
        query_params = {"copy": copy_nr, "role": ROLE_ANSWER, "name": question_name}

        cursor = self._execute(
            query_str, query_params,
            error=f"Could not compute the number of question {question_name!r} (copy={copy_nr})",
        )

        row = cursor.fetchone()

        if row is None:
            raise AmcDbManagerError(f"Question name {question_name!r} not found for copy {copy_nr}")

        return row[0]

    # ------------------------------------------------------------------
    # layout_box
    # ------------------------------------------------------------------
    def select_copy_question_page(self, copy, question: str) -> int | None:
        """First page of a copy on which a question appears, or None."""
        query_str = (
            "SELECT MIN(lb.page) "
            "FROM layout_box lb "
            "INNER JOIN layout_question lq ON lq.question = lb.question "
            "WHERE lb.student = :copy AND lq.name = :question"
        )
        query_params = {"copy": copy, "question": question}

        cursor = self._execute(
            query_str, query_params,
            error=f"Could not find the page of question {question!r} (copy={copy})",
        )

        row = cursor.fetchone()

        return row[0] if row else None

    def get_question_start_page_by_student(self, question_name: str, student_id: int) -> list[dict[str, Any]]:
        """Every page of a copy on which a question appears: dicts with keys student, question, name, page."""
        query_str = (
            "SELECT DISTINCT b.student, q.question, q.name, b.page "
            "FROM layout_box b "
            "INNER JOIN layout_question q ON q.question = b.question "
            "WHERE q.name = :question_name AND b.student = :student "
            "ORDER BY b.page"
        )
        query_params = {"question_name": question_name, "student": student_id}

        cursor = self._execute(
            query_str, query_params,
            error=f"Could not read the pages of question {question_name!r} (copy={student_id})",
        )

        return [
            {"student": student, "question": question, "name": name, "page": page}
            for student, question, name, page in cursor.fetchall()
        ]

    def get_question_name_by_student_page(self, student_id: int, page_no) -> str | None:
        """
        Name of a question on a page of a copy. If the page has no box, the question
        continuing from the closest previous page. None if there is none.
        """
        query_str = (
            "SELECT q.name "
            "FROM layout_box b "
            "INNER JOIN layout_question q ON q.question = b.question "
            "WHERE b.student = :student AND b.page <= :page "
            "ORDER BY b.page DESC, b.question "
            "LIMIT 1"
        )
        query_params = {"student": student_id, "page": page_no}

        cursor = self._execute(
            query_str, query_params,
            error=f"Could not find the question of page {page_no} (copy={student_id})",
        )

        row = cursor.fetchone()

        return row[0] if row else None

    def get_page_layout_boxes(self, student: int, page_nr) -> list[dict[str, Any]]:
        """All the boxes of a page of a copy, with all their columns."""
        query_str = (
            "SELECT * FROM layout_box "
            "WHERE student = :student AND page = :page "
            "ORDER BY question, answer"
        )
        query_params = {"student": student, "page": page_nr}

        cursor = self._execute(
            query_str, query_params,
            error=f"Could not read the layout boxes of page {page_nr} (copy={student})",
        )

        return self._rows_as_dicts(cursor)

    # ------------------------------------------------------------------
    # layout_association
    # ------------------------------------------------------------------
    def select_associations(self) -> dict[str, int]:
        """
        The pre-association of the copies (\\AMCassociation{<ID>} in the LaTeX source, written when AMC prepares the
        project, before any scan): {<ID>: <copy number>}, empty when the project has none.
        """
        query_str = "SELECT student, id FROM layout_association"

        cursor = self._execute(query_str, error="Could not read the pre-association of the copies")

        return {str(row_id).strip(): student for student, row_id in cursor.fetchall()
                if row_id is not None and str(row_id).strip()}


def normalize_amc_id(value) -> str:
    """'0032' and '32' are the same ID: a CSV read by pandas loses the leading zeros of the IDs printed in the QR codes."""
    text = str(value).strip()
    return str(int(text)) if text.isdigit() else text


@lru_cache(maxsize=64)
def _associations(amc_data_path: str, mtime: float) -> dict[str, int]:
    # mtime: read again when AMC prepares the project again
    try:
        with AmcLayoutDbManager(amc_data_path=amc_data_path) as amc_layout_db_manager:
            return amc_layout_db_manager.select_associations()
    except AmcDbManagerError:
        logger.exception("Could not read the pre-association of the AMC project %s", amc_data_path)
        return {}


@lru_cache(maxsize=64)
def _copy_numbers_by_reserved_copy(amc_data_path: str, mtime: float) -> dict[int, int]:
    """The AMC copy of each reserved copy number (F-5 -> 9006005, see utils/copy_numbers.py)."""
    reserved = {}
    for row_id, copy_nr in _associations(amc_data_path, mtime).items():
        reserved_copy_no = encode_text_copy_id(row_id)
        if reserved_copy_no is not None:
            reserved[reserved_copy_no] = copy_nr
    return reserved


@lru_cache(maxsize=64)
def _copy_numbers_by_id(amc_data_path: str, mtime: float) -> dict[str, int]:
    associations = _associations(amc_data_path, mtime)
    # The review copy directories are numbers. With an ID that isn't one (F-6), the copies can't have been numbered by
    # ID: their scans were numbered by AMC copy (older projects), so the review copy is the AMC copy. Mapping them
    # anyway would give each copy the layout of the student whose ID is its number.
    if any(not normalize_amc_id(row_id).isdigit() for row_id in associations):
        return {}
    return {normalize_amc_id(row_id): copy_nr for row_id, copy_nr in associations.items()}


def get_amc_copy_nr(amc_data_path, review_copy_nr) -> int:
    """
    The AMC copy number of a review copy. The review copies are numbered by the QR codes of the pages, which hold the
    ID of the students list (\\ID), while AMC numbers its copies 1, 2, 3... in the order of the list: the
    pre-association of the project (see select_associations) gives the AMC copy of an ID. Without it, with an ID that
    isn't a number (the scans were then numbered by AMC copy), or for an ID it does not know, the review copy number
    is the AMC one. A reserved copy number (9006005, given to the pages of ID F-5) is the AMC copy of its ID.
    """
    layout_path = Path(amc_data_path) / AmcDbFile.LAYOUT.value
    copy_nr = None
    if layout_path.is_file():
        data_path, mtime = str(Path(amc_data_path)), layout_path.stat().st_mtime
        if decode_copy_no(review_copy_nr) is not None:
            copy_nr = _copy_numbers_by_reserved_copy(data_path, mtime).get(int(str(review_copy_nr).strip()))
        if copy_nr is None:
            copy_nr = _copy_numbers_by_id(data_path, mtime).get(normalize_amc_id(review_copy_nr))
    return copy_nr if copy_nr is not None else int(str(review_copy_nr).strip())
