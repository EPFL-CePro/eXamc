from django.test import SimpleTestCase

from examc_app.utils.copy_numbers import decode_copy_no, encode_text_copy_id


class CopyNumbersTests(SimpleTestCase):
    def test_encode(self):
        self.assertEqual(encode_text_copy_id("F-5"), 9_006_005)
        self.assertEqual(encode_text_copy_id("F-005"), 9_006_005)
        self.assertEqual(encode_text_copy_id("f5"), 9_006_005)
        self.assertEqual(encode_text_copy_id("A-999"), 9_001_999)
        self.assertEqual(encode_text_copy_id("Z-1"), 9_026_001)

    def test_ids_without_reserved_copy(self):
        for copy_id in ("5", "F-0", "F-1000", "FG-5", "Ada Lovelace", "", "F-"):
            self.assertIsNone(encode_text_copy_id(copy_id), copy_id)

    def test_decode(self):
        self.assertEqual(decode_copy_no("9006005"), "F-5")
        self.assertEqual(decode_copy_no(9_026_001), "Z-1")
        for copy_no in ("0005", "123456", "9000005", "9027001", "9006000", "abc", None):
            self.assertIsNone(decode_copy_no(copy_no), copy_no)
