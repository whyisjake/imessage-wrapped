import contextlib
import csv
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from message_db import GROUP, MessageDB, build_contacts, load_script  # noqa: E402

ANN, BOB, SHORT_CODE = "+15035550001", "+15035550002", "72345"


def setUpModule():
    os.environ["TZ"] = "America/Los_Angeles"
    time.tzset()


class ReportTest(unittest.TestCase):
    """Runs the whole script against generated databases."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.script = load_script()
        self.script.DB_PATH = self.dir / "chat.db"
        self.script.CONTACTS_DB_PATH = self.dir / "AddressBook-v22.abcddb"
        self.messages = MessageDB(self.script.DB_PATH)
        self.addCleanup(lambda: self.messages.db.close())

    def contacts(self, *people):
        build_contacts(self.script.CONTACTS_DB_PATH, people)

    def run_report(self, *args):
        self.messages.db.commit()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.script.main(list(args) or ["2025"])
        return out.getvalue()

    def run_csv(self, *args):
        path = self.dir / "out.csv"
        self.run_report(*(args or ("2025",)), "--csv", str(path))
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.reader(f))[1:]

    def section(self, name, *args):
        """CSV rows for one section, as {label: value}."""
        return {label: value for sec, label, value in self.run_csv(*args) if sec == name}


class ArgumentTest(ReportTest):
    def test_year_after_csv_flag_is_not_a_filename(self):
        chat = self.messages.chat(ANN)
        self.messages.message(chat, datetime(2024, 5, 1, 9))
        cwd = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, cwd)
        self.assertIn("Wrapped 2024", self.run_report("--csv", "2024"))
        self.assertTrue((self.dir / "imessage-wrapped-2024.csv").exists())

    def test_year_and_both_filenames(self):
        args = ["2024", "--csv", "a.csv", "--card", "b.png"]
        self.assertEqual(self.script.pop_flag(args, "--csv"), (True, "a.csv"))
        self.assertEqual(self.script.pop_flag(args, "--card"), (True, "b.png"))
        self.assertEqual(args, ["2024"])


class BaselineTest(ReportTest):
    def two_way_streak(self, chat, days=10):
        for i in range(days):
            when = datetime(2025, 3, 4, 23, 30) + timedelta(days=i)
            self.messages.message(chat, when, sent=True)
            self.messages.message(chat, when)

    def test_streak_across_daylight_saving_change(self):
        self.two_way_streak(self.messages.chat(ANN))
        self.assertEqual(self.section("Streaks (days)")[ANN], "10")

    def test_one_way_messages_are_not_a_streak(self):
        chat = self.messages.chat(SHORT_CODE)
        for i in range(30):
            self.messages.message(chat, datetime(2025, 6, 1, 9) + timedelta(days=i))
        self.assertEqual(self.section("Streaks (days)"), {})

    def test_year_boundary_uses_local_time(self):
        chat = self.messages.chat(ANN)
        self.messages.message(chat, datetime(2024, 12, 31, 23, 30), sent=True)
        self.messages.message(chat, datetime(2025, 12, 31, 23, 30), sent=True)
        self.messages.message(chat, datetime(2025, 12, 31, 23, 31), sent=True)
        self.assertEqual(self.section("Messages")["Total"], "2")
        self.assertEqual(self.section("Messages", "2024")["Total"], "1")
        self.assertEqual(self.section("Sent by Hour")["11 PM"], "2")

    def test_card_has_no_names(self):
        self.contacts(("Ann", "Example", ["(503) 555-0001"], []))
        self.two_way_streak(self.messages.chat(ANN))
        group = self.messages.chat(ANN, BOB, name="Secret Group")
        self.messages.message(group, datetime(2025, 7, 1, 9))
        card = self.dir / "card.svg"
        self.assertIn("Ann Example", self.run_report("2025", "--card", str(card)))
        svg = card.read_text(encoding="utf-8")
        self.assertIn(">10<", svg)
        for private in ("Ann", "Example", "Secret", ANN, BOB):
            self.assertNotIn(private, svg)

    def test_failed_png_falls_back_to_svg(self):
        self.messages.message(self.messages.chat(ANN), datetime(2025, 7, 1, 9))
        error = subprocess.CalledProcessError(1, "sips")
        with mock.patch.object(self.script.subprocess, "run", side_effect=error):
            out = self.run_report("2025", "--card", str(self.dir / "card.png"))
        self.assertIn("the card is an SVG", out)
        self.assertTrue((self.dir / "card.svg").exists())
        self.assertFalse((self.dir / "card.png").exists())

    def test_no_messages_for_year(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_report("2019")
        self.assertEqual(caught.exception.code, 0)


class AccuracyTest(ReportTest):
    def send(self, chat, count, start=datetime(2025, 5, 1, 9), **kwargs):
        for i in range(count):
            self.messages.message(chat, start + timedelta(minutes=i), **kwargs)

    def test_group_messages_credit_no_member(self):
        self.send(self.messages.chat(ANN, BOB, "+15035550003", name="Team"), 30)
        self.assertEqual(self.section("Top Contacts"), {})
        self.assertEqual(self.section("Top Contacts by Month"), {})

    def test_group_messages_still_count_in_totals(self):
        self.send(self.messages.chat(ANN, BOB), 30)
        self.assertEqual(self.section("Messages")["Total"], "30")
        self.assertEqual(self.section("Messages by Month")["May"], "30")
        self.assertEqual(self.section("Bubbles")["iMessage"], "30")

    def test_group_with_one_member_left_is_still_a_group(self):
        chat = self.messages.chat(ANN, style=GROUP)
        for day in range(3):
            self.send(chat, 1, datetime(2025, 5, 1 + day, 9))
            self.send(chat, 1, datetime(2025, 5, 1 + day, 10), sent=True)
        self.assertEqual(self.section("Top Contacts"), {})
        self.assertEqual(self.section("Streaks (days)"), {})

    def test_phone_and_email_merge(self):
        self.contacts(("Ann", "Example", ["(503) 555-0001"], ["Ann@Example.com"]))
        self.send(self.messages.chat(ANN), 10)
        self.send(self.messages.chat("ann@example.com"), 5)
        self.assertEqual(self.section("Top Contacts"), {"Ann Example": "15"})
        self.assertEqual(self.section("Top Contacts by Month"), {"May - Ann Example": "15"})

    def test_split_contact_outside_top_ten_qualifies_when_combined(self):
        self.contacts(("Ann", "Example", [ANN], ["ann@example.com"]))
        for i in range(10):
            self.send(self.messages.chat(f"+1503555010{i}"), 8)
        self.send(self.messages.chat(ANN), 5)
        self.send(self.messages.chat("ann@example.com"), 5)
        self.assertEqual(self.section("Top Contacts")["Ann Example"], "10")

    def test_short_code_does_not_match_a_longer_number(self):
        self.contacts(("Ann", "Example", ["+1 (503) 723-4500"], []))
        self.send(self.messages.chat(SHORT_CODE), 3)
        self.assertEqual(self.section("Top Contacts"), {SHORT_CODE: "3"})

    def test_removed_reactions_are_not_counted(self):
        chat = self.messages.chat(ANN)
        self.send(chat, 1)
        self.send(chat, 1, sent=True, kind=2001)
        self.send(chat, 1, sent=True, kind=3000)
        self.send(chat, 1, sent=True, kind=3006, emoji="🫡")
        self.assertEqual(self.section("Reactions")["Given"], "1")
        self.assertEqual(self.section("Custom Reactions"), {})
        self.assertEqual(self.section("Top Reactions"), {"👍": "1"})

    def test_bubbles_account_for_every_message(self):
        chat = self.messages.chat(ANN)
        for service, count in [("iMessage", 5), ("SMS", 4), ("RCS", 3), ("Pigeon", 2), (None, 1), ("", 1)]:
            self.send(chat, count, service=service)
        bubbles = self.section("Bubbles")
        self.assertEqual(bubbles, {"iMessage": "5", "SMS": "4", "RCS": "3", "Pigeon": "2", "Unknown": "2"})
        self.assertEqual(sum(map(int, bubbles.values())), int(self.section("Messages")["Total"]))
        self.assertEqual(self.section("Top Green Bubble Contacts"), {ANN: "7"})

    def test_csv_has_texting_style_and_streak_dates(self):
        chat = self.messages.chat(ANN)
        for day in (1, 2):
            self.send(chat, 1, datetime(2025, 5, day, 23))
            self.send(chat, 1, datetime(2025, 5, day, 23, 5), sent=True)
        self.assertEqual(self.section("Texting Style"), {"Style": "🦉 Night owl"})
        self.assertEqual(self.section("Streak Dates"), {ANN: "2025-05-01 to 2025-05-02"})

    def test_message_listed_in_two_chats_counts_once(self):
        chat, other = self.messages.chat(ANN), self.messages.chat(ANN)
        message = self.messages.message(chat, datetime(2025, 5, 1, 9))
        self.messages.db.execute("INSERT INTO chat_message_join VALUES (?, ?, 0)", (other, message))
        self.assertEqual(self.section("Top Contacts"), {ANN: "1"})


if __name__ == "__main__":
    unittest.main()
