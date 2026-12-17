#!/usr/bin/env python3
"""
Checks the attributedBody decoder against your own Messages database.

Usage: python3 tests/check_decoder.py

Compares the decoded text with the text column wherever a message has both.
Read-only, and prints counts only, never message text.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from message_db import load_script  # noqa: E402


def main():
    script = load_script()
    db = script.get_db()
    matched = mismatched = skipped = 0
    for text, body in db.execute("""
        SELECT text, attributedBody FROM message
        WHERE associated_message_type = 0 AND text != '' AND attributedBody IS NOT NULL
    """):
        decoded = script.decode_body(body)
        if decoded is None:
            skipped += 1
        elif decoded == text:
            matched += 1
        else:
            mismatched += 1
    db.close()
    print(f"Matched: {matched:,}  Mismatched: {mismatched:,}  Couldn't be read: {skipped:,}")
    if not matched:
        print("No messages had both columns filled in, so the decoder could not be checked.")
    sys.exit(1 if mismatched or not matched else 0)


if __name__ == "__main__":
    main()
