from django.test import SimpleTestCase

from examc_app.utils.review_functions import find_copy_position_in_group

# The shape built by get_copies_pages_by_group
PAGES = [
    {"copyNo": "0001", "pageNo": "03", "marked": False, "comment": False},
    {"copyNo": "0001", "pageNo": "04", "marked": False, "comment": False},
    {"copyNo": "0002", "pageNo": "05", "marked": False, "comment": False},
]


class FindCopyPositionInGroupTests(SimpleTestCase):
    def test_first_page_of_the_copy_1_based(self):
        self.assertEqual(find_copy_position_in_group(PAGES, "2"), 3)

    def test_leading_zeros_dont_matter(self):
        self.assertEqual(find_copy_position_in_group(PAGES, "0001"), 1)
        self.assertEqual(find_copy_position_in_group(PAGES, "1"), 1)

    def test_copy_without_page_in_the_group(self):
        self.assertIsNone(find_copy_position_in_group(PAGES, "3"))

    def test_invalid_copy_number(self):
        self.assertIsNone(find_copy_position_in_group(PAGES, "abc"))
        self.assertIsNone(find_copy_position_in_group(PAGES, None))
