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


if __name__ == "__main__":
    unittest.main()
