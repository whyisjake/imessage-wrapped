import contextlib
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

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

    def test_missed_day_ends_a_streak(self):
        chat = self.messages.chat(ANN)
        for day in (1, 2, 3, 5, 6):
            self.messages.message(chat, datetime(2025, 5, day, 9), sent=True)
            self.messages.message(chat, datetime(2025, 5, day, 10))
        self.assertEqual(self.section("Streak Dates"), {ANN: "2025-05-01 to 2025-05-03"})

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

    def streak_card(self, *args):
        self.contacts(("Ann", "Example", [ANN], []))
        self.two_way_streak(self.messages.chat(ANN))
        card = self.dir / "card.svg"
        self.run_report("2025", "--card", str(card), *args)
        svg = card.read_text(encoding="utf-8")
        ElementTree.fromstring(svg)
        return svg

    def test_streak_name_is_used_as_typed(self):
        svg = self.streak_card("--streak-name", "Mom & <Dad>")
        self.assertIn("days in a row texting Mom &amp; &lt;Dad&gt;", svg)
        self.assertNotIn("Ann", svg)

    def test_long_streak_name_gets_smaller_text(self):
        svg = self.streak_card("--streak-name", "my best friend in the whole wide world")
        caption = next(line for line in svg.splitlines() if "days in a row" in line)
        self.assertLess(int(caption.split('font-size="')[1].split('"')[0]), 42)

    def test_streak_name_mistakes_are_explained(self):
        for args in (["--card", "--streak-name"], ["--streak-name", "--card"], ["--streak-name", "Mom"]):
            with self.assertRaises(SystemExit) as caught:
                self.run_report("2025", *args)
            self.assertIn("--streak-name", str(caught.exception.code))

    def test_streak_name_without_a_streak(self):
        self.messages.message(self.messages.chat(ANN), datetime(2025, 7, 1, 9))
        card = self.dir / "card.svg"
        out = self.run_report("2025", "--card", str(card), "--streak-name", "Mom")
        self.assertIn("no streak", out)
        self.assertNotIn("Mom", card.read_text(encoding="utf-8"))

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
        self.assertEqual(self.section("Reaction Style"), {"👍": "1"})
        self.assertEqual(self.section("Top Reactions"), {"👍": "1"})

    def test_card_ranks_custom_reactions(self):
        chat = self.messages.chat(ANN)
        self.send(chat, 1)
        self.send(chat, 2, sent=True, kind=2000)
        self.send(chat, 3, sent=True, kind=2006, emoji="🫡")
        card = self.dir / "card.svg"
        self.run_report("2025", "--card", str(card))
        svg = card.read_text(encoding="utf-8")
        self.assertIn("🫡", svg)
        self.assertLess(svg.index("🫡"), svg.index("❤️"))

    def test_group_events_are_not_messages(self):
        chat = self.messages.chat(ANN, BOB, name="Team")
        self.send(chat, 2)
        self.send(chat, 3, item_type=2)
        self.assertEqual(self.section("Messages")["Total"], "2")
        self.assertEqual(self.section("Bubbles")["iMessage"], "2")
        self.assertEqual(self.section("Top Groups"), {"Team": "2"})

    def test_chat_with_yourself_is_left_out(self):
        me = "+15035559999"
        self.contacts(("Dad", None, [me], []))
        own = self.messages.chat(me)
        for day in range(1, 6):
            self.send(own, 1, datetime(2025, 5, day, 23), sent=True, text="🎉")
            self.send(own, 1, datetime(2025, 5, day, 23), to=me)
        self.send(own, 1, sent=True, kind=2000)
        self.send(self.messages.chat(ANN), 2, to=me)
        rows = self.run_csv()
        self.assertEqual(self.section("Messages"), {"Total": "2", "Sent": "0", "Received": "2"})
        self.assertEqual(self.section("Reactions")["Given"], "0")
        self.assertEqual(self.section("Bubbles")["iMessage"], "2")
        self.assertEqual(self.section("Top Contacts"), {ANN: "2"})
        self.assertFalse({"Streaks (days)", "Top Emoji", "Sent by Hour"} & {row[0] for row in rows})
        self.assertFalse([row for row in rows if "Dad" in row[1]])

    def test_group_name_cannot_be_a_spreadsheet_formula(self):
        self.send(self.messages.chat(ANN, BOB, name='=HYPERLINK("http://x")'), 1)
        self.assertEqual(self.section("Top Groups"), {'\'=HYPERLINK("http://x")': "1"})

    def test_names_from_every_contacts_source(self):
        self.contacts(("Ann", "Example", [ANN], []))
        source = self.dir / "Sources" / "ABC"
        source.mkdir(parents=True)
        build_contacts(source / "AddressBook-v22.abcddb",
                       [("Bob", "Sample", [BOB], []), ("Other", "Name", [ANN], [])])
        self.send(self.messages.chat(ANN), 2)
        self.send(self.messages.chat(BOB), 1)
        self.assertEqual(self.section("Top Contacts"), {"Ann Example": "2", "Bob Sample": "1"})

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


class YearOverYearTest(ReportTest):
    def send(self, count, start):
        chat = self.messages.chat(ANN)
        for i in range(count):
            self.messages.message(chat, start + timedelta(minutes=i))

    def test_percentage_change_and_zero_before(self):
        self.send(100, datetime(2024, 1, 5, 9))
        self.send(150, datetime(2025, 1, 5, 9))
        chat = self.messages.chat(BOB)
        self.messages.message(chat, datetime(2025, 2, 1, 9), sent=True)
        change = self.section("Change from 2024")
        self.assertEqual(change["Total"], "+51%")
        self.assertEqual(change["Received"], "+50%")
        self.assertEqual(change["Sent"], "+1")
        self.assertEqual(change["Reactions given"], "0")
        self.assertNotIn("partial", self.run_report())

    def test_change_format(self):
        for current, previous, expected in [(80, 100, "-20%"), (999, 1000, "0%"), (0, 0, "0"), (5, 0, "+5")]:
            self.assertEqual(self.script.format_change(current, previous), expected)

    def test_no_previous_year_leaves_section_out(self):
        self.send(3, datetime(2025, 1, 5, 9))
        self.assertEqual(self.section("Change from 2024"), {})
        self.assertNotIn("Compared with", self.run_report())

    def test_year_in_progress_compares_same_dates(self):
        self.send(10, datetime(2024, 3, 1, 9))
        self.send(90, datetime(2024, 9, 1, 9))
        self.send(20, datetime(2025, 3, 1, 9))
        clock = mock.Mock(wraps=datetime)
        clock.now.return_value = datetime(2025, 6, 1, 12)
        with mock.patch.object(self.script, "datetime", clock):
            self.assertIn("same dates", self.run_report())
            self.assertEqual(self.section("Change from 2024")["Total"], "+100%")

    def test_partial_previous_year_is_labeled(self):
        self.send(10, datetime(2024, 6, 3, 9))
        self.send(10, datetime(2025, 6, 3, 9))
        self.assertIn("partial: 2024 messages start Jun 03", self.run_report())


class GroupTest(ReportTest):
    def test_named_group_counts_each_message_once(self):
        chat = self.messages.chat(ANN, BOB, "+15035550003", name="Team")
        for i in range(4):
            self.messages.message(chat, datetime(2025, 5, 1, 9, i), sent=i == 0)
        self.assertEqual(self.section("Top Groups"), {"Team": "4"})

    def test_unnamed_group_shows_three_members(self):
        self.contacts(("Ann", "Example", [ANN], []))
        chat = self.messages.chat(ANN, *[f"+1503555010{i}" for i in range(4)])
        self.messages.message(chat, datetime(2025, 5, 1, 9))
        self.assertEqual(self.section("Top Groups"), {"+15035550100, +15035550101, +15035550102 +2": "1"})

    def test_split_group_merges(self):
        for name in ("Old name", "New name"):
            chat = self.messages.chat(ANN, BOB, name=name, group_id="G1")
            self.messages.message(chat, datetime(2025, 5, 1, 9))
        self.assertEqual(self.section("Top Groups"), {"New name": "2"})

    def test_same_name_merges_only_with_same_members(self):
        for group_id, members in [("G1", (ANN, BOB)), ("G2", (BOB, ANN)), ("G3", (ANN, "+15035550003"))]:
            chat = self.messages.chat(*members, name="Team", group_id=group_id)
            self.messages.message(chat, datetime(2025, 5, 1, 9))
        rows = [row[1:] for row in self.run_csv() if row[0] == "Top Groups"]
        self.assertEqual(rows, [["Team", "2"], ["Team", "1"]])

    def test_database_without_newer_columns(self):
        self.messages.db.close()
        self.script.DB_PATH = self.dir / "old.db"
        self.messages = MessageDB(self.script.DB_PATH, newer_columns=False)
        self.messages.message(self.messages.chat(ANN, BOB, name="Team"), datetime(2025, 5, 1, 9))
        self.assertEqual(self.section("Top Groups"), {"Team": "1"})

    def test_no_groups_leaves_section_out(self):
        self.messages.message(self.messages.chat(ANN), datetime(2025, 5, 1, 9))
        self.assertNotIn("Busiest Groups", self.run_report())


class ConversationTest(ReportTest):
    def setUp(self):
        super().setUp()
        self.ann = self.messages.chat(ANN)

    def talk(self, *turns, chat=None):
        """turns are (datetime, sent)."""
        for when, sent in turns:
            self.messages.message(chat or self.ann, when, sent=sent)

    def replies(self):
        return self.section("Median Reply Time (within 8 hours)")

    def starts(self):
        return self.section("Conversations Started (after 8 quiet hours)")

    def test_replies_and_starts(self):
        day = datetime(2025, 5, 1)
        self.talk((day.replace(hour=9), False), (day.replace(hour=9, minute=10), True),
                  (day.replace(hour=21), True))
        self.assertEqual(self.replies(), {"Overall - You": "10 min", f"{ANN} - You": "10 min"})
        self.assertEqual(self.starts(), {
            "Overall - You": "1", "Overall - Them": "1", f"{ANN} - You": "1", f"{ANN} - Them": "1"})

    def test_reply_is_timed_from_their_last_message(self):
        day = datetime(2025, 5, 1, 9)
        self.talk((day, False), (day + timedelta(minutes=5), False),
                  (day + timedelta(minutes=20), False), (day + timedelta(minutes=23), True))
        self.assertEqual(self.replies()["Overall - You"], "3 min")

    def test_gap_ignores_daylight_saving_change(self):
        self.talk((datetime(2025, 3, 8, 21), False), (datetime(2025, 3, 9, 5), True))
        self.assertEqual(self.replies()["Overall - You"], "7 hr 0 min")
        self.assertEqual(self.starts()["Overall - You"], "0")

    def test_reply_time_is_a_median(self):
        day = datetime(2025, 5, 1, 9)
        for i, minutes in enumerate((1, 2, 60)):
            start = day + timedelta(days=i)
            self.talk((start, False), (start + timedelta(minutes=minutes), True))
        self.assertEqual(self.replies()["Overall - You"], "2 min")

    def test_eight_hour_boundary(self):
        day = datetime(2025, 5, 1, 9)
        self.talk((day, False), (day + timedelta(hours=7, minutes=59), True))
        self.assertEqual(self.replies()["Overall - You"], "7 hr 59 min")
        self.assertEqual(self.starts()["Overall - You"], "0")
        bob = self.messages.chat(BOB)
        self.talk((day, False), (day + timedelta(hours=8), True), chat=bob)
        self.assertEqual(self.starts()[f"{BOB} - You"], "1")
        self.assertNotIn(f"{BOB} - You", self.replies())

    def test_conversation_across_new_year_adds_no_start(self):
        self.talk((datetime(2024, 12, 31, 23, 55), False), (datetime(2025, 1, 1, 0, 5), True),
                  (datetime(2025, 1, 1, 0, 6), False))
        self.assertEqual(self.starts()["Overall - You"], "0")
        self.assertEqual(self.starts()["Overall - Them"], "0")
        self.assertEqual(self.replies()["Overall - You"], "10 min")
        self.assertEqual(self.section("Top Contacts"), {ANN: "2"})

    def test_one_way_senders_add_no_starts(self):
        day = datetime(2025, 5, 1, 9)
        self.talk((day, False), (day + timedelta(minutes=1), True))
        alerts = self.messages.chat(SHORT_CODE)
        self.talk(*[(day + timedelta(days=i), False) for i in range(20)], chat=alerts)
        self.assertEqual(self.starts()["Overall - Them"], "1")
        self.assertIn("within 8 hours", self.run_report())
        self.assertIn("8+ quiet hours", self.run_report())

    def test_phone_and_email_form_one_timeline(self):
        self.contacts(("Ann", "Example", [ANN], ["ann@example.com"]))
        email = self.messages.chat("ann@example.com")
        day = datetime(2025, 5, 1, 9)
        self.talk((day, False))
        self.talk((day + timedelta(minutes=4), True), chat=email)
        self.assertEqual(self.replies()["Ann Example - You"], "4 min")


def typedstream(text, length=None):
    """A minimal attributedBody in the layout Messages uses."""
    data = text.encode("utf-8")
    size = len(data) if length is None else length
    if size < 0x80:
        prefix = bytes([size])
    elif size < 0x10000:
        prefix = b"\x81" + size.to_bytes(2, "little")
    else:
        prefix = b"\x82" + size.to_bytes(4, "little")
    return (b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00"
            b"\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+"
            + prefix + data + b"\x86\x84\x02iI")


class EmojiTest(ReportTest):
    def send(self, text=None, body=None, sent=True):
        chat = self.messages.chat(ANN)
        self.messages.message(chat, datetime(2025, 5, 1, 9), sent=sent, text=text, body=body)

    def test_body_lengths(self):
        for size in (0, 1, 127, 128, 70_000):
            self.assertEqual(self.script.decode_body(typedstream("a" * size)), "a" * size)

    def test_bad_bodies_are_rejected(self):
        for body in (b"", b"nothing here", typedstream("short", length=90),
                     typedstream("hello")[:-12], b"NSString\x01\x94\x84\x01+\x02\xff\xfe"):
            self.assertIsNone(self.script.decode_body(body), body)

    def test_text_first_then_body(self):
        self.send(text="🎉", body=typedstream("🫡"))
        self.send(body=typedstream("🔥🔥"))
        self.send(text="", body=typedstream("🔥"))
        self.assertEqual(self.section("Top Emoji"), {"🔥": "3", "🎉": "1"})

    def test_unreadable_messages_are_reported(self):
        self.send(text="🎉")
        self.send(body=b"garbage")
        self.assertIn("1 message couldn't be read", self.run_report())
        self.assertEqual(self.section("Emoji Messages Skipped"), {"Count": "1"})

    def test_emoji_sequences(self):
        find = self.script.find_emoji
        self.assertEqual(find("👩‍👩‍👧 🇺🇸 1️⃣ 👍🏽 👍 ❤️ ☝🏽 ❤️‍🔥 🏴󠁧󠁢󠁥󠁮󠁧󠁿"),
                         ["👩‍👩‍👧", "🇺🇸", "1️⃣", "👍", "👍", "❤️", "☝️", "❤️‍🔥", "🏴󠁧󠁢󠁥󠁮󠁧󠁿"])
        self.assertEqual(find("Call 503-555 #1 * © ® ™ → done"), [])

    def test_received_emoji_are_not_counted(self):
        self.send(text="🎉", sent=False)
        self.assertEqual(self.section("Top Emoji"), {})

    def test_message_text_is_never_output(self):
        secret = "zanzibar-passphrase"
        self.send(text=f"{secret} 🎉")
        self.send(body=typedstream(f"{secret} 🎉"))
        card, table = self.dir / "c.svg", self.dir / "c.csv"
        out = self.run_report("2025", "--csv", str(table), "--card", str(card))
        self.assertIn("🎉  2", out)
        for output in (out, card.read_text(encoding="utf-8"), table.read_text(encoding="utf-8")):
            self.assertNotIn(secret, output)


class HtmlReportTest(ReportTest):
    def page(self, *args):
        path = self.dir / "report.html"
        self.run_report("2025", "--html", str(path), *args)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        return path.read_text(encoding="utf-8")

    def add_messages(self):
        self.contacts(("Ann", "<script>alert(1)</script>", [ANN], []))
        chat = self.messages.chat(ANN)
        for day in (1, 2, 3):
            self.messages.message(chat, datetime(2025, 5, day, 9), text="secret-phrase 🎉", sent=True)
            self.messages.message(chat, datetime(2025, 5, day, 10), service="SMS")
        self.messages.message(chat, datetime(2025, 5, 3, 11), sent=True, kind=2000)
        group = self.messages.chat(ANN, BOB, name="Team & <b>friends</b>")
        self.messages.message(group, datetime(2025, 5, 4, 9))

    def test_page_has_every_section_and_no_message_text(self):
        self.add_messages()
        page = self.page()
        for title in ("Messages by month", "When you text", "Most texted", "Busiest groups",
                      "Longest streaks", "Blue and green bubbles", "Who texts first",
                      "Your most-used emoji", "Top reactions", "Your reaction style",
                      "Top green bubble contacts", "Most texted by month"):
            self.assertIn(f"<h2>{title}", page)
        self.assertNotIn("secret-phrase", page)

    def test_names_are_escaped(self):
        self.add_messages()
        page = self.page("--streak-name", "<i>Mom</i>")
        self.assertIn("Team &amp; &lt;b&gt;friends&lt;/b&gt;", page)
        self.assertIn("texting &lt;i&gt;Mom&lt;/i&gt;", page)
        for raw in ("<script>alert", "<b>friends", "<i>Mom"):
            self.assertNotIn(raw, page)

    def test_page_loads_nothing_from_the_internet(self):
        self.add_messages()
        page = self.page()
        self.assertIn("default-src 'none'", page)
        self.assertNotRegex(page, r"""(src|href)=|url\((?!#bg\))|@import""")

    def test_page_with_only_received_messages(self):
        self.messages.message(self.messages.chat(SHORT_CODE), datetime(2025, 5, 1, 9))
        page = self.page()
        self.assertNotIn("When you text", page)
        self.assertNotIn("Who texts first", page)
        self.assertNotIn("from 2024", page)

    def test_year_after_html_flag_is_not_a_filename(self):
        args = ["--html", "2024"]
        self.assertEqual(self.script.pop_flag(args, "--html"), (True, None))
        self.assertEqual(args, ["2024"])


class CheckTest(ReportTest):
    """--check tells the Mac app what it can read and which years have messages."""

    def setUp(self):
        super().setUp()
        # Messages and Contacts are in separate folders, as they are on a Mac
        self.messages.db.close()
        self.folders = {}
        for name in ("Messages", "AddressBook"):
            self.folders[name] = self.dir / name
            self.folders[name].mkdir()
            self.addCleanup(self.folders[name].chmod, 0o700)
        self.script.DB_PATH = self.folders["Messages"] / "chat.db"
        self.script.CONTACTS_DB_PATH = self.folders["AddressBook"] / "AddressBook-v22.abcddb"
        self.messages = MessageDB(self.script.DB_PATH)

    def check(self, *args):
        return json.loads(self.run_report("--check", *args))

    def add_years(self):
        self.contacts(("Ann", "Example", [ANN], []))
        chat = self.messages.chat(ANN)
        self.messages.message(chat, datetime(2024, 5, 1, 9), text="secret-phrase")
        for day in (1, 2):
            self.messages.message(chat, datetime(2025, 5, day, 9), sent=True)
            self.messages.message(chat, datetime(2025, 5, day, 10))

    def test_years_and_access(self):
        self.add_years()
        self.assertEqual(self.check(), {"messages": "ok", "contacts": "ok", "years": [2024, 2025]})

    def test_streak_for_a_year(self):
        self.add_years()
        self.assertIs(self.check("2025")["streak"], True)
        self.assertIs(self.check("2024")["streak"], False)

    def test_output_has_no_personal_details(self):
        self.add_years()
        output = self.run_report("--check", "2025")
        for private in ("Ann", "Example", ANN, "secret-phrase"):
            self.assertNotIn(private, output)

    def test_missing_messages(self):
        self.script.DB_PATH.unlink()
        self.assertEqual(self.check("2025"), {
            "messages": "missing", "contacts": "missing", "years": [], "streak": False})
        self.script.DB_PATH.parent.rmdir()
        self.assertEqual(self.check()["messages"], "missing")
        self.folders["Messages"].mkdir()

    def test_unreadable_messages_file_is_denied(self):
        self.add_years()
        self.script.DB_PATH.chmod(0)
        self.assertEqual(self.check()["messages"], "denied")

    def test_unreadable_messages_folder_is_denied(self):
        self.add_years()
        self.messages.db.commit()
        self.folders["Messages"].chmod(0)
        self.assertEqual(self.check()["messages"], "denied")

    def test_unreadable_contacts_folder_is_denied(self):
        self.add_years()
        self.folders["AddressBook"].chmod(0)
        self.assertEqual(self.check("2025"), {
            "messages": "ok", "contacts": "denied", "years": [2024, 2025], "streak": True})

    def test_contacts_only_in_a_synced_source(self):
        source = self.folders["AddressBook"] / "Sources" / "ABC"
        source.mkdir(parents=True)
        build_contacts(source / "AddressBook-v22.abcddb", [])
        self.assertEqual(self.check()["contacts"], "ok")

    def test_no_messages(self):
        self.assertEqual(self.check()["messages"], "ok")
        self.assertEqual(self.check()["years"], [])

    def test_file_that_isnt_a_database_is_unreadable(self):
        self.script.DB_PATH.write_bytes(b"not a database" * 100)
        self.assertEqual(self.check("2025"), {
            "messages": "unreadable", "contacts": "missing", "years": [], "streak": False})

    def test_folder_in_place_of_a_database_is_unreadable(self):
        self.script.DB_PATH.unlink()
        self.script.DB_PATH.mkdir()
        self.assertEqual(self.check()["messages"], "unreadable")

    def test_broken_contacts_source_doesnt_hide_good_contacts(self):
        self.contacts(("Ann", "Example", [ANN], []))
        source = self.folders["AddressBook"] / "Sources" / "ABC"
        source.mkdir(parents=True)
        (source / "AddressBook-v22.abcddb").write_bytes(b"not a database" * 100)
        self.assertEqual(self.check()["contacts"], "ok")

    def test_streak_uses_every_readable_contacts_source(self):
        email = "ann@example.com"
        self.contacts(("Ann", "Example", [ANN], [email]))
        source = self.folders["AddressBook"] / "Sources" / "ABC"
        source.mkdir(parents=True)
        build_contacts(source / "AddressBook-v22.abcddb", [])
        source.chmod(0)
        self.addCleanup(source.chmod, 0o700)
        # One day by phone and one by email: a streak only once both are Ann
        for day, handle in ((1, ANN), (2, email)):
            chat = self.messages.chat(handle)
            self.messages.message(chat, datetime(2025, 5, day, 9), sent=True)
            self.messages.message(chat, datetime(2025, 5, day, 10))
        result = self.check("2025")
        self.assertEqual(result["contacts"], "denied")
        self.assertIs(result["streak"], True)

    def test_year_with_only_messages_to_yourself_is_left_out(self):
        self.add_years()
        self.messages.message(self.messages.chat(BOB), datetime(2023, 5, 1, 9), to=BOB)
        self.assertEqual(self.check()["years"], [2024, 2025])


if __name__ == "__main__":
    unittest.main()
