#!/usr/bin/env python3
"""
Checks the attributedBody decoder against your own Messages database.

Usage: python3 tests/check_decoder.py

Compares the decoded text with the text column wherever a message has both.
A few messages differ slightly between the two, so it fails only if their emoji differ.
Read-only, and prints counts only, never message text.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from message_db import load_script  # noqa: E402


ATTACHMENT = "\ufffc"  # Invisible marker that only attributedBody keeps


def main():
    script = load_script()
    db = script.get_db()
    matched = mismatched = emoji_differ = skipped = 0
    for text, body in db.execute("""
        SELECT text, attributedBody FROM message
        WHERE associated_message_type = 0 AND text != '' AND attributedBody IS NOT NULL
    """):
        decoded = script.decode_body(body)
        if decoded is None:
            skipped += 1
        elif decoded.replace(ATTACHMENT, "") == text.replace(ATTACHMENT, ""):
            matched += 1
        else:
            mismatched += 1
            emoji_differ += script.find_emoji(decoded) != script.find_emoji(text)
    db.close()
    print(f"Matched: {matched:,}  Mismatched: {mismatched:,}  Couldn't be read: {skipped:,}")
    print(f"Mismatched with different emoji: {emoji_differ:,}")
    if not matched:
        print("No messages had both columns filled in, so the decoder could not be checked.")
    sys.exit(1 if emoji_differ or not matched else 0)


if __name__ == "__main__":
    main()
