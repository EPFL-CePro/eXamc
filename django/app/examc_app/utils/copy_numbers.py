"""
Copy numbers for the pages of students whose ID isn't a number.

The review copies are directories named by number: the copy ID in the QR code of their pages. A students list can also
have IDs such as F-5. Their pages are set aside at import, with a copy number in a reserved range to assign them to:
9000000 + 1000 x the rank of the letter (F = 6) + the number, so F-5 and F-005 are copy 9006005. The range is far
above any real ID (SCIPERs have 6 digits), and each letter has its own block, so F-5 and G-5 don't collide.
"""

import re

ENCODED_COPY_BASE = 9_000_000
_LETTER_BLOCK = 1000
# A letter, an optional dash, and 1 to 999 (leading zeros ignored)
_TEXT_COPY_ID = re.compile(r"^([A-Za-z])-?0*(\d{1,3})$")


def encode_text_copy_id(copy_id) -> int | None:
    """The reserved copy number of an ID such as F-5 (9006005), None for any other ID."""
    match = _TEXT_COPY_ID.match(str(copy_id).strip())
    if not match:
        return None
    letter, number = match.group(1).upper(), int(match.group(2))
    if number == 0:
        return None
    return ENCODED_COPY_BASE + (ord(letter) - ord("A") + 1) * _LETTER_BLOCK + number


def decode_copy_no(copy_no) -> str | None:
    """The ID of a reserved copy number (9006005 -> F-5), None for any other copy number."""
    try:
        value = int(str(copy_no).strip())
    except (TypeError, ValueError):
        return None
    letter_rank, number = divmod(value - ENCODED_COPY_BASE, _LETTER_BLOCK)
    if not 1 <= letter_rank <= 26 or number == 0:
        return None
    return f"{chr(ord('A') + letter_rank - 1)}-{number}"
