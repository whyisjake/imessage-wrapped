#!/usr/bin/env python3
"""
iMessage Wrapped — Your year in emoji and reactions

Usage: python3 imessage-wrapped.py [year] [--csv [filename.csv]] [--card [filename.png]]
       [--html [filename.html]] [--streak-name NAME]
       python3 imessage-wrapped.py --check [year]
Default: Current year - 1

Requires: Full Disk Access for Terminal
(System Settings → Privacy & Security → Full Disk Access)
"""

import csv
import glob
import html
import json
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import NamedTuple
from xml.sax.saxutils import escape

def pop_flag(args, flag):
    """Remove a flag and its optional filename from args. Returns (present, filename)."""
    if flag not in args:
        return False, None
    i = args.index(flag)
    args.pop(i)
    # A year or another flag after this one is not a filename
    if i < len(args) and not args[i].startswith("--") and not args[i].isdigit():
        return True, args.pop(i)
    return True, None


def pop_streak_name(args):
    """Remove --streak-name and its required value from args. Returns the name or None."""
    if "--streak-name" not in args:
        return None
    i = args.index("--streak-name")
    args.pop(i)
    if i == len(args) or args[i].startswith("--") or not args[i].strip():
        sys.exit("❌ --streak-name needs a name, e.g. --card --streak-name Mom")
    return args.pop(i).strip()


DB_PATH = Path.home() / "Library/Messages/chat.db"
CONTACTS_DB_PATH = Path.home() / "Library/Application Support/AddressBook/AddressBook-v22.abcddb"

# iMessage stores dates as nanoseconds since 2001-01-01
APPLE_EPOCH_OFFSET = 978307200

# SQL expression for a message's date and time in this Mac's time zone
LOCAL_TIME = f"datetime(date/1000000000 + {APPLE_EPOCH_OFFSET}, 'unixepoch', 'localtime')"

# Reactions, and group events such as renames and people joining, are also stored as rows
IS_MESSAGE = "(associated_message_type = 0 AND COALESCE(item_type, 0) = 0)"

# Codes 2000-2007 add a reaction. 3000-3007 record that one was removed.
IS_REACTION = "associated_message_type BETWEEN 2000 AND 2007"

# chat.style values
GROUP_CHAT = 43
DIRECT_CHAT = 45

# A quiet gap this long starts a new conversation
CONVERSATION_GAP = timedelta(hours=8)

GREEN_SERVICES = ("SMS", "RCS")

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Texting style by the hours you send the most per hour
TEXTING_STYLES = [
    ("🌅 Early bird", range(5, 9)),
    ("☀️ Daytime texter", range(9, 17)),
    ("🌆 Evening texter", range(17, 22)),
    ("🦉 Night owl", [22, 23, 0, 1, 2, 3, 4]),
]

def _emoji_pattern():
    """Match whole emoji, including flags, keycaps, skin tones and joined sequences."""
    tone = "[\U0001F3FB-\U0001F3FF]"
    # Shown as emoji by default
    picture = (
        f"(?!{tone})[\u231A\u231B\u23E9-\u23EC\u23F0\u23F3\u25FD\u25FE\u2614\u2615\u2648-\u2653"
        "\u267F\u2693\u26A1\u26AA\u26AB\u26BD\u26BE\u26C4\u26C5\u26CE\u26D4\u26EA\u26F2\u26F3"
        "\u26F5\u26FA\u26FD\u2705\u270A\u270B\u2728\u274C\u274E\u2753-\u2755\u2757\u2795-\u2797"
        "\u27B0\u27BF\u2B1B\u2B1C\u2B50\u2B55\U0001F004\U0001F0CF\U0001F18E\U0001F191-\U0001F19A"
        "\U0001F201\U0001F21A\U0001F22F\U0001F232-\U0001F236\U0001F238-\U0001F23A\U0001F250\U0001F251"
        "\U0001F300-\U0001F64F\U0001F680-\U0001F6FF\U0001F7E0-\U0001F7F0\U0001F90C-\U0001F9FF"
        "\U0001FA70-\U0001FAFF]"
    )
    # Plain symbols that become emoji only with a variation selector or skin tone
    symbol = "[\u00A9\u00AE\u203C\u2049\u2122\u2139\u2190-\u2BFF\u3030\u303D\u3297\u3299]"
    single = f"(?:{picture}\uFE0F?{tone}?|{symbol}(?:\uFE0F{tone}?|{tone}))"
    joined = f"(?:\u200D(?:{picture}|{symbol})\uFE0F?{tone}?)*"
    flag = "[\U0001F1E6-\U0001F1FF]{2}"
    region_flag = "\U0001F3F4[\U000E0020-\U000E007F]+"
    keycap = "[0-9#*]\uFE0F?\u20E3"
    return re.compile(f"{region_flag}|{flag}|{keycap}|{single}{joined}")


EMOJI = _emoji_pattern()
SKIN_TONE = re.compile("[\U0001F3FB-\U0001F3FF]")

# Tapback type mapping
TAPBACKS = {
    2000: "❤️",   # Loved
    2001: "👍",   # Liked
    2002: "👎",   # Disliked
    2003: "😂",   # Laughed
    2004: "‼️",   # Emphasized
    2005: "❓",   # Questioned
}

def get_db():
    """Connect to the iMessage database (read-only)."""
    if not DB_PATH.exists():
        print(f"❌ Database not found at {DB_PATH}")
        print("Make sure you're running this on a Mac with Messages.app configured.")
        sys.exit(1)
    try:
        return sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    except sqlite3.OperationalError as e:
        print(f"❌ Can't open database: {e}")
        print("Grant Full Disk Access to your terminal in System Settings.")
        sys.exit(1)

def hide_self_chats(cur):
    """
    Create counted_message, a temporary view of every message except those in
    chats with yourself. Read stats from it. The database itself isn't changed.
    """
    cur.execute("CREATE TEMP TABLE self_message (id INTEGER PRIMARY KEY)")
    columns = {row[1] for row in cur.execute("PRAGMA table_info(message)")}
    if "destination_caller_id" in columns:
        # It's a chat with yourself if messages from its address were sent to that same address
        cur.execute(f"""
            INSERT OR IGNORE INTO self_message
            SELECT message_id FROM chat_message_join WHERE chat_id IN (
                SELECT c.ROWID
                FROM chat c
                JOIN chat_handle_join chj ON c.ROWID = chj.chat_id
                JOIN handle h ON chj.handle_id = h.ROWID
                JOIN chat_message_join cmj ON c.ROWID = cmj.chat_id
                JOIN message m ON cmj.message_id = m.ROWID
                WHERE c.style = {DIRECT_CHAT} AND m.is_from_me = 0
                AND LOWER(m.destination_caller_id) = LOWER(h.id)
            )
        """)
    cur.execute("""
        CREATE TEMP VIEW counted_message AS
        SELECT ROWID AS id, date, is_from_me, service, item_type, text, attributedBody,
            associated_message_type, associated_message_emoji
        FROM message WHERE ROWID NOT IN (SELECT id FROM self_message)
    """)


def period_filter(start, end):
    """SQL condition for messages from start up to, but not including, end (local time)."""
    return f"{LOCAL_TIME} >= '{start}' AND {LOCAL_TIME} < '{end}'"


def date_filter(year):
    """SQL condition for messages in a year."""
    return period_filter(f"{year}-01-01", f"{year + 1}-01-01")


def phone_key(number):
    """
    Digits to match a phone number on. Uses the last ten, so country codes and
    formatting don't matter, and keeps shorter numbers such as short codes whole.
    """
    return "".join(filter(str.isdigit, number))[-10:]


def load_contacts():
    """Map phone keys and lowercase emails to names, from every Contacts source."""
    names = {}
    sources = glob.glob(str(CONTACTS_DB_PATH.parent / "Sources" / "*" / CONTACTS_DB_PATH.name))
    for path in [str(CONTACTS_DB_PATH), *sorted(sources)]:
        try:
            # Opening it read-only fails if it's missing or can't be read
            contacts_db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            for table, column, key in [
                ("ZABCDPHONENUMBER", "ZFULLNUMBER", phone_key),
                ("ZABCDEMAILADDRESS", "ZADDRESS", str.lower),
            ]:
                rows = contacts_db.execute(f"""
                    SELECT a.{column}, r.ZFIRSTNAME, r.ZLASTNAME
                    FROM {table} a JOIN ZABCDRECORD r ON r.Z_PK = a.ZOWNER
                    WHERE a.{column} IS NOT NULL
                """)
                for address, first, last in rows:
                    name = " ".join(part for part in (first, last) if part)
                    if name and key(address):
                        names.setdefault(key(address), name)
            contacts_db.close()
        except (OSError, sqlite3.DatabaseError):
            # Contacts are optional, so fall back to phone numbers and emails
            continue
    return names


def get_contact_name(address, contacts):
    """Name for a phone number or email, or the address itself if unknown."""
    address = address.strip()
    if "@" in address:
        return contacts.get(address.lower(), address.lower())
    return contacts.get(phone_key(address), address)


class DirectMessage(NamedTuple):
    person: str     # Contact name, so someone's phone and email count as one person
    sent: bool
    local: datetime
    service: str
    elapsed: timedelta  # Time since Apple's epoch, so clock changes don't affect gaps


def get_direct_messages(cur, year, contacts):
    """
    One-on-one messages in time order, each counted once. Starts one conversation
    gap before the year, so January 1 can tell a reply from a new conversation.
    """
    start = datetime(year, 1, 1) - CONVERSATION_GAP
    cur.execute(f"""
        SELECT m.id, h.id, m.is_from_me, {LOCAL_TIME}, m.service, m.date
        FROM counted_message m
        JOIN chat_message_join cmj ON m.id = cmj.message_id
        JOIN chat c ON cmj.chat_id = c.ROWID
        JOIN chat_handle_join chj ON c.ROWID = chj.chat_id
        JOIN handle h ON chj.handle_id = h.ROWID
        WHERE {period_filter(start, f"{year + 1}-01-01")}
        AND {IS_MESSAGE} AND c.style = {DIRECT_CHAT}
        ORDER BY m.date, m.id
    """)
    messages = {}
    for row_id, address, sent, local, service, date in cur.fetchall():
        if row_id not in messages:
            messages[row_id] = DirectMessage(
                get_contact_name(address, contacts), bool(sent),
                datetime.fromisoformat(local), service, timedelta(microseconds=date // 1000))
    return list(messages.values())


def get_totals(cur, start, end):
    """Headline counts for a period, in display order."""
    cur.execute(f"""
        SELECT
            COUNT(CASE WHEN {IS_MESSAGE} THEN 1 END),
            COUNT(CASE WHEN {IS_MESSAGE} AND is_from_me = 1 THEN 1 END),
            COUNT(CASE WHEN {IS_MESSAGE} AND is_from_me = 0 THEN 1 END),
            COUNT(CASE WHEN {IS_REACTION} AND is_from_me = 1 THEN 1 END),
            COUNT(CASE WHEN {IS_REACTION} AND is_from_me = 0 THEN 1 END)
        FROM counted_message
        WHERE {period_filter(start, end)}
    """)
    return cur.fetchone()


def format_change(current, previous):
    """Percentage change, or the plain difference when there was nothing before."""
    if previous:
        percent = round(100 * (current - previous) / previous)
        return f"{percent:+d}%" if percent else "0%"
    return f"{current:+,}" if current else "0"


def get_groups(cur, year, contacts, limit=10):
    """Busiest group chats: [(name, message count)]."""
    columns = {row[1] for row in cur.execute("PRAGMA table_info(chat)")}
    # Messages can split one group over several chats that share this ID
    group_id = "NULLIF(c.original_group_id, '')" if "original_group_id" in columns else "NULL"
    cur.execute(f"""
        SELECT DISTINCT c.ROWID, COALESCE({group_id}, c.ROWID), c.display_name, m.id
        FROM counted_message m
        JOIN chat_message_join cmj ON m.id = cmj.message_id
        JOIN chat c ON cmj.chat_id = c.ROWID
        WHERE {date_filter(year)} AND {IS_MESSAGE} AND c.style = {GROUP_CHAT}
        ORDER BY c.ROWID
    """)
    messages, names, chats = defaultdict(set), {}, defaultdict(set)
    for chat_id, group, name, message_id in cur.fetchall():
        messages[group].add(message_id)
        chats[group].add(chat_id)
        if name:
            names[group] = name  # Later chats replace earlier names
    # It can also split one without linking the parts, so merge by name and members too
    merged = defaultdict(set)
    for group, message_ids in messages.items():
        members = get_members(cur, chats[group], contacts)
        merged[names.get(group) or describe_members(members), members or group].update(message_ids)
    busiest = sorted(merged.items(), key=lambda item: -len(item[1]))[:limit]
    return [(name, len(message_ids)) for (name, _), message_ids in busiest]


def get_members(cur, chat_ids, contacts):
    """Names of everyone in these chats, sorted."""
    cur.execute(f"""
        SELECT h.id FROM chat_handle_join chj JOIN handle h ON chj.handle_id = h.ROWID
        WHERE chj.chat_id IN ({",".join(map(str, chat_ids))})
    """)
    return tuple(sorted({get_contact_name(address, contacts) for (address,) in cur.fetchall()}))


def describe_members(members):
    """Name an unnamed group after its members, e.g. "Ann, Bob, Cy +2"."""
    extra = f" +{len(members) - 3}" if len(members) > 3 else ""
    return ", ".join(members[:3]) + extra if members else "Unnamed group"


class Conversations:
    """Conversation starts and reply times with one person, keyed by whether you sent them."""

    def __init__(self):
        self.starts = {True: 0, False: 0}
        self.replies = {True: [], False: []}


def get_conversations(messages, year):
    """
    Conversations per person, for people you exchanged messages with in the year.
    Leaving out one-way senders keeps login codes and alerts from counting as starts.
    """
    people, sides, previous = defaultdict(Conversations), defaultdict(set), {}
    for message in messages:
        last = previous.get(message.person)
        previous[message.person] = message
        if message.local.year != year:
            continue
        person = people[message.person]
        sides[message.person].add(message.sent)
        if last is None or message.elapsed - last.elapsed >= CONVERSATION_GAP:
            person.starts[message.sent] += 1
        elif message.sent != last.sent:
            person.replies[message.sent].append(message.elapsed - last.elapsed)
    return {name: person for name, person in people.items() if len(sides[name]) == 2}


def combine_conversations(people):
    overall = Conversations()
    for person in people:
        for sent in (True, False):
            overall.starts[sent] += person.starts[sent]
            overall.replies[sent] += person.replies[sent]
    return overall


def format_duration(duration):
    seconds = round(duration.total_seconds())
    if seconds < 60:
        return f"{seconds} sec"
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours} hr {minutes} min" if hours else f"{minutes} min"


def decode_body(body):
    """
    Read the plain text from an attributedBody blob, or None if it can't be read.
    Recent macOS versions leave the text column empty and store an archived
    NSAttributedString, where the text follows "NSString", a "+" and its length.
    """
    marker = body.find(b"NSString")
    plus = body.find(b"+", marker, marker + 20) if marker >= 0 else -1
    if plus < 0 or plus + 1 >= len(body):
        return None
    start, size = plus + 2, body[plus + 1]
    if size in (0x81, 0x82):
        width = 2 if size == 0x81 else 4
        size = int.from_bytes(body[start:start + width], "little")
        start += width
    elif size > 0x82:
        return None
    data = body[start:start + size]
    if len(data) < size:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def find_emoji(text):
    """Every emoji in the text, with skin tones removed."""
    found = []
    for emoji in EMOJI.findall(text):
        emoji = SKIN_TONE.sub("", emoji)
        # Symbols such as ☝ need the selector back to show as emoji
        found.append(emoji + "\uFE0F" if len(emoji) == 1 and emoji < "\u3300" and not EMOJI.match(emoji) else emoji)
    return found


def get_top_emoji(cur, year, limit=10):
    """
    Emoji in messages you sent: ([(emoji, count)], messages that couldn't be read).
    Only counts leave this function. Message text must never be printed or saved.
    """
    cur.execute(f"""
        SELECT text, attributedBody FROM counted_message
        WHERE {date_filter(year)} AND {IS_MESSAGE} AND is_from_me = 1
    """)
    counts, shown, skipped = Counter(), {}, 0
    for text, body in cur:
        if not text and body:
            text = decode_body(body)
            if text is None:
                skipped += 1
        for emoji in find_emoji(text or ""):
            key = emoji.replace("\uFE0F", "")
            shown.setdefault(key, emoji)
            counts[key] += 1
    return [(shown[key], cnt) for key, cnt in counts.most_common(limit)], skipped


def csv_label(label):
    """Stop spreadsheets from running a group or contact name as a formula."""
    # Labels that start with a phone number are fine without function or command characters
    is_phone = re.fullmatch(r"\+\d+[\w ,.+@-]*", label)
    return f"'{label}" if label.startswith(("=", "+", "-", "@", "\t", "\r")) and not is_phone else label


def write_csv(csv_rows, year, filename=None):
    """Write collected stats to a CSV file."""
    filename = filename or f"imessage-wrapped-{year}.csv"
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Section", "Label", "Value"])
        writer.writerows((section, csv_label(label), value) for section, label, value in csv_rows)
    print(f"\n📄 CSV saved to {filename}")


def format_hour(hour):
    """12-hour label, e.g. 0 -> 12 AM, 15 -> 3 PM."""
    return f"{hour % 12 or 12} {'AM' if hour < 12 else 'PM'}"


def get_hourly_sent(cur, year):
    """Messages you sent in each local hour of the day, as a 24-item list."""
    cur.execute(f"""
        SELECT CAST(strftime('%H', {LOCAL_TIME}) AS INTEGER) as hour, COUNT(*)
        FROM counted_message
        WHERE {date_filter(year)} AND {IS_MESSAGE} AND is_from_me = 1
        GROUP BY hour
    """)
    counts = dict(cur.fetchall())
    return [counts.get(hour, 0) for hour in range(24)]


def texting_style(hourly):
    """Name the part of the day with the highest hourly send rate."""
    return max(TEXTING_STYLES, key=lambda s: sum(hourly[h] for h in s[1]) / len(s[1]))[0]


def longest_streak(days):
    """Longest run of consecutive dates. Returns (length, first day, last day)."""
    best = (0, None, None)
    start = previous = None
    for day in sorted(days):
        if previous is None or day - previous != timedelta(days=1):
            start = day
        previous = day
        length = (day - start).days + 1
        if length > best[0]:
            best = (length, start, day)
    return best


def get_streaks(messages, limit=5):
    """
    Longest daily streaks in one-on-one chats: [(name, length, first day, last day)].
    A day counts only if you both sent a message, so automated texts don't qualify.
    """
    sides = defaultdict(set)
    for message in messages:
        sides[message.person, message.local.date()].add(message.sent)
    days = defaultdict(set)
    for (person, day), seen in sides.items():
        if len(seen) == 2:
            days[person].add(day)
    streaks = [(name, *longest_streak(d)) for name, d in days.items()]
    streaks = [s for s in streaks if s[1] >= 2]
    return sorted(streaks, key=lambda s: -s[1])[:limit]


def build_card_svg(year, headline, stats, reactions):
    """
    Build the shareable card. It must never include names from Contacts or Messages,
    only a name the user typed with --streak-name.

    headline is (number, caption), stats is [(label, value)], and reactions is
    [(emoji, count)]. Uses Arial because sips ignores bold for Helvetica.
    """
    parts = []

    def text(x, y, size, content, opacity=1, extra=""):
        parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="#ffffff" '
            f'fill-opacity="{opacity}" {extra}>{content}</text>'
        )

    bold = 'font-weight="700"'
    number, caption = headline
    text(100, 140, 48, f"My iMessage Wrapped {year}", extra=bold)
    text(92, 390, 250, number, extra=bold)
    # Shrink long captions to fit the card's width
    text(100, 465, min(42, 42 * 42 // len(caption)), escape(caption))
    for i, (label, value) in enumerate(stats):
        y = 600 + i * 86
        text(100, y, 38, label, opacity=0.8)
        text(980, y, 48, value, extra=f'{bold} text-anchor="end"')
    if reactions:
        text(100, 1120, 32, "My top reactions", opacity=0.8)
    for i, (emoji, count) in enumerate(reactions[:3]):
        # The trailing space stops sips from clipping the emoji
        text(100 + i * 300, 1190, 52, f"{emoji} ", extra='xml:space="preserve"')
        text(175 + i * 300, 1190, 48, f"{count:,}", extra=bold)
    text(100, 1285, 28, "github.com/whyisjake/imessage-wrapped", opacity=0.7)

    body = "\n".join(parts)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1350" viewBox="0 0 1080 1350">
<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="#0a5fd8"/><stop offset="1" stop-color="#5b2bb5"/>
</linearGradient></defs>
<rect width="1080" height="1350" fill="url(#bg)"/>
<g font-family="Arial, sans-serif">
{body}
</g>
</svg>
"""


def write_card(svg, year, filename=None):
    """Save the card as a PNG using macOS's built-in sips, or as an SVG."""
    target = Path(filename or f"imessage-wrapped-{year}.png")
    if target.suffix.lower() != ".svg":
        target = target.with_suffix(".png")
        with tempfile.TemporaryDirectory() as tmp:
            source, rendered = Path(tmp) / "card.svg", Path(tmp) / "card.png"
            source.write_text(svg, encoding="utf-8")
            try:
                subprocess.run(
                    ["sips", "-s", "format", "png", str(source), "--out", str(rendered)],
                    check=True, capture_output=True,
                )
            except (OSError, subprocess.CalledProcessError):
                pass
            if rendered.exists():
                shutil.copyfile(rendered, target)
                print(f"\n🖼️  Card saved to {target}")
                return
        target = target.with_suffix(".svg")
        print("\n⚠️  This Mac couldn't make a PNG, so the card is an SVG.")
    target.write_text(svg, encoding="utf-8")
    print(f"\n🖼️  Card saved to {target}")


def get_change(cur, year, totals):
    """Change from the previous year, or None if it has no messages."""
    last_year, now = year - 1, datetime.now()
    in_progress = year == now.year
    end = f"{last_year}-{now:%m-%d %H:%M:%S}" if in_progress else f"{year}-01-01"
    previous = get_totals(cur, f"{last_year}-01-01", end)
    if not previous[0]:
        return None
    cur.execute(f"SELECT MIN({LOCAL_TIME}) FROM counted_message WHERE {date_filter(last_year)}")
    first = datetime.fromisoformat(cur.fetchone()[0])
    notes = ["same dates"] if in_progress else []
    if first.month > 1:
        notes.append(f"partial: {last_year} messages start {first:%b %d}")
    labels = ["Total", "Sent", "Received", "Reactions given"]
    return {
        "year": last_year,
        "notes": f" ({', '.join(notes)})" if notes else "",
        "changes": [(label, format_change(current, before))
                    for label, current, before in zip(labels, totals, previous)],
    }


def describe_conversations(people, direct):
    """Starts and median reply times, overall and for the five most-texted people."""
    if not people:
        return []
    closest = [name for name, _ in Counter(m.person for m in direct).most_common() if name in people]
    rows = [("Overall", combine_conversations(people.values()))]
    rows += [(name, people[name]) for name in closest[:5]]
    sides = [("You", True), ("Them", False)]
    return [{
        "name": name,
        "starts": {side: person.starts[sent] for side, sent in sides},
        "replies": {side: format_duration(median(person.replies[sent]))
                    for side, sent in sides if person.replies[sent]},
    } for name, person in rows]


def collect_stats(cur, year):
    """Every stat for the year, or None if there are no messages. Includes contact names."""
    totals = get_totals(cur, f"{year}-01-01", f"{year + 1}-01-01")
    total, sent, received, given, got = totals
    if total == 0:
        return None

    contacts = load_contacts()
    timeline = get_direct_messages(cur, year, contacts)
    direct = [m for m in timeline if m.local.year == year]

    def count(sql):
        return cur.execute(sql).fetchall()

    reaction_style = count(f"""
        SELECT associated_message_type, COUNT(*) as cnt
        FROM counted_message
        WHERE {date_filter(year)}
        AND associated_message_type BETWEEN 2000 AND 2005
        AND is_from_me = 1
        GROUP BY associated_message_type
        ORDER BY cnt DESC
    """)
    custom_reactions = count(f"""
        SELECT associated_message_emoji, COUNT(*) as cnt
        FROM counted_message
        WHERE {date_filter(year)}
        AND {IS_REACTION} AND associated_message_emoji IS NOT NULL
        AND is_from_me = 1
        GROUP BY associated_message_emoji
        ORDER BY cnt DESC
        LIMIT 10
    """)
    by_month = dict(count(f"""
        SELECT CAST(strftime('%m', {LOCAL_TIME}) AS INTEGER) as month, COUNT(*)
        FROM counted_message
        WHERE {date_filter(year)} AND {IS_MESSAGE}
        GROUP BY month
    """))
    top_reactions = count(f"""
        SELECT
            COALESCE(associated_message_emoji,
                CASE associated_message_type
                    WHEN 2000 THEN '❤️'
                    WHEN 2001 THEN '👍'
                    WHEN 2002 THEN '👎'
                    WHEN 2003 THEN '😂'
                    WHEN 2004 THEN '‼️'
                    WHEN 2005 THEN '❓'
                END
            ) as emoji,
            COUNT(*) as cnt
        FROM counted_message
        WHERE {date_filter(year)} AND {IS_REACTION}
        GROUP BY emoji
        HAVING emoji IS NOT NULL
        ORDER BY cnt DESC
        LIMIT 10
    """)
    bubbles = dict(count(f"""
        SELECT COALESCE(NULLIF(service, ''), 'Unknown') as bubble, COUNT(*) as cnt
        FROM counted_message
        WHERE {date_filter(year)} AND {IS_MESSAGE}
        GROUP BY bubble
        ORDER BY cnt DESC
    """))
    top_emoji, emoji_skipped = get_top_emoji(cur, year)
    contacts_by_month = [
        (name, Counter(m.person for m in direct if m.local.month == i).most_common(10))
        for i, name in enumerate(MONTHS, 1)]

    return {
        "year": year,
        "total": total,
        "sent": sent,
        "received": received,
        "reactions_given": given,
        "reactions_received": got,
        "change": get_change(cur, year, totals),
        "reaction_style": [(TAPBACKS[code], cnt) for code, cnt in reaction_style],
        "custom_reactions": custom_reactions,
        "months": [(name, by_month.get(i, 0)) for i, name in enumerate(MONTHS, 1)],
        "hourly": get_hourly_sent(cur, year),
        "streaks": get_streaks(direct),
        "conversations": describe_conversations(get_conversations(timeline, year), direct),
        "top_emoji": top_emoji,
        "emoji_skipped": emoji_skipped,
        "top_reactions": top_reactions,
        "bubbles": list({"iMessage": 0, "SMS": 0, **bubbles}.items()),
        "green_contacts": Counter(
            m.person for m in direct if m.service in GREEN_SERVICES).most_common(10),
        "groups": get_groups(cur, year, contacts),
        "top_contacts": Counter(m.person for m in direct).most_common(10),
        "contacts_by_month": [(name, top) for name, top in contacts_by_month if top],
    }


def busiest_hour(hourly):
    return hourly.index(max(hourly))


def print_report(stats):
    """Print every stat to the terminal."""
    def ranking(rows, indent="   "):
        for name, cnt in rows:
            print(f"{indent}{name}  {cnt:,}")

    print(f"\n📱 Messages")
    print(f"   Total:    {stats['total']:,}")
    print(f"   Sent:     {stats['sent']:,}")
    print(f"   Received: {stats['received']:,}")

    print(f"\n💬 Reactions")
    print(f"   Given:    {stats['reactions_given']:,}")
    print(f"   Received: {stats['reactions_received']:,}")

    change = stats["change"]
    if change:
        print(f"\n📊 Compared with {change['year']}{change['notes']}")
        for label, value in change["changes"]:
            print(f"   {label + ':':<17}{value}")

    print(f"\n🏆 Your Reaction Style")
    ranking(stats["reaction_style"])
    if not stats["reaction_style"]:
        print("   (no reactions given)")

    if stats["custom_reactions"]:
        print(f"\n🎯 Your Custom Reactions")
        ranking(stats["custom_reactions"])

    print(f"\n📈 Messages by Month")
    most = max(cnt for _, cnt in stats["months"])
    for name, cnt in stats["months"]:
        bar = "█" * int(20 * cnt / most)
        print(f"   {name}  {bar} {cnt:,}")

    if stats["sent"]:
        hourly = stats["hourly"]
        peak = busiest_hour(hourly)
        print(f"\n⏰ When You Text")
        print(f"   {texting_style(hourly)}")
        print(f"   Busiest hour: {format_hour(peak)}  ({hourly[peak]:,} sent)")
        print("   " + "".join("▁▂▃▄▅▆▇█"[round(7 * cnt / hourly[peak])] for cnt in hourly))
        print(f"   12a   6a    12p   6p")

    if stats["streaks"]:
        print(f"\n🔥 Longest Streaks (days in a row you both texted)")
        for name, length, first, last in stats["streaks"]:
            print(f"   {name}  {length} days  ({first:%b %d} – {last:%b %d})")

    if stats["conversations"]:
        print(f"\n👋 Who Texts First (first message after 8+ quiet hours)")
        for row in stats["conversations"]:
            print(f"   {row['name']}:  you {row['starts']['You']:,}, them {row['starts']['Them']:,}")
        print(f"\n⚡ Median Reply Time (replies within 8 hours)")
        for row in stats["conversations"]:
            replies = row["replies"]
            print(f"   {row['name']}:  you {replies.get('You', '—')}, them {replies.get('Them', '—')}")

    if stats["top_emoji"] or stats["emoji_skipped"]:
        print(f"\n😀 Your Most-Used Emoji (in messages)")
        ranking(stats["top_emoji"])
        if stats["emoji_skipped"]:
            print(f"   ({describe_skipped(stats['emoji_skipped'])})")

    print(f"\n🌟 Top Reactions (All)")
    ranking(stats["top_reactions"])

    labels = {
        "iMessage": "🔵 iMessage (blue):",
        "SMS": "🟢 SMS (green):",
        "RCS": "🟢 RCS (green):",
    }
    print(f"\n🔵🟢 Blue vs Green Bubbles")
    for service, cnt in stats["bubbles"]:
        label = labels.get(service, f"⚪ {service}:")
        print(f"   {label:<21} {cnt:,}  ({100 * cnt / stats['total']:.1f}%)")

    if stats["green_contacts"]:
        print(f"\n📲 Top Green Bubble Contacts (consider Signal! 😎)")
        ranking(stats["green_contacts"])

    if stats["groups"]:
        print(f"\n👨‍👩‍👧 Top 10 Busiest Groups")
        ranking(stats["groups"])

    print(f"\n👥 Top 10 Most Texted (one-on-one)")
    ranking(stats["top_contacts"])
    if not stats["top_contacts"]:
        print("   (no one-on-one messages)")

    if stats["contacts_by_month"]:
        print(f"\n📅 Top 10 Most Texted by Month (one-on-one)")
    for month, top in stats["contacts_by_month"]:
        print(f"\n   {month}:")
        ranking(top, indent="      ")

    print("\n" + "=" * 40)
    print(f"📊 Data from ~/Library/Messages/chat.db")
    print(f"🕐 Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}\n")


def describe_skipped(count):
    return f"{count:,} message{'s' if count != 1 else ''} couldn't be read"


def build_csv_rows(stats):
    """Every stat as (section, label, value)."""
    rows = [
        ("Messages", "Total", stats["total"]),
        ("Messages", "Sent", stats["sent"]),
        ("Messages", "Received", stats["received"]),
        ("Reactions", "Given", stats["reactions_given"]),
        ("Reactions", "Received", stats["reactions_received"]),
    ]

    def add(section, pairs):
        rows.extend((section, label, value) for label, value in pairs)

    if stats["change"]:
        add(f"Change from {stats['change']['year']}", stats["change"]["changes"])
    add("Reaction Style", stats["reaction_style"])
    add("Custom Reactions", stats["custom_reactions"])
    add("Messages by Month", stats["months"])
    if stats["sent"]:
        add("Texting Style", [("Style", texting_style(stats["hourly"]))])
        add("Sent by Hour", [(format_hour(hour), cnt) for hour, cnt in enumerate(stats["hourly"])])
    for name, length, first, last in stats["streaks"]:
        add("Streaks (days)", [(name, length)])
        add("Streak Dates", [(name, f"{first} to {last}")])
    for section, key in [("Conversations Started (after 8 quiet hours)", "starts"),
                         ("Median Reply Time (within 8 hours)", "replies")]:
        for row in stats["conversations"]:
            add(section, [(f"{row['name']} - {side}", value) for side, value in row[key].items()])
    add("Top Emoji", stats["top_emoji"])
    if stats["emoji_skipped"]:
        add("Emoji Messages Skipped", [("Count", stats["emoji_skipped"])])
    add("Top Reactions", stats["top_reactions"])
    add("Bubbles", stats["bubbles"])
    add("Top Green Bubble Contacts", stats["green_contacts"])
    add("Top Groups", stats["groups"])
    add("Top Contacts", stats["top_contacts"])
    for month, top in stats["contacts_by_month"]:
        add("Top Contacts by Month", [(f"{month} - {name}", cnt) for name, cnt in top])
    return rows


def build_card(stats, streak_name=None):
    """The shareable card for these stats, as an SVG."""
    total = f"{stats['total']:,}"
    if stats["streaks"]:
        length = stats["streaks"][0][1]
        headline = (length, f"days in a row texting {streak_name or 'the same person'}")
        lines = [("Messages", total)]
    else:
        headline = (total, "messages sent and received")
        lines = []
    lines += [
        ("Sent", f"{stats['sent']:,}"),
        ("Received", f"{stats['received']:,}"),
        ("Reactions given", f"{stats['reactions_given']:,}"),
        ("Busiest month", max(stats["months"], key=lambda month: month[1])[0]),
    ]
    if stats["sent"]:
        lines.append(("Busiest hour", format_hour(busiest_hour(stats["hourly"]))))
    given = Counter(dict(stats["reaction_style"])) + Counter(dict(stats["custom_reactions"]))
    return build_card_svg(stats["year"], headline, lines, given.most_common(3))


# The policy blocks every network request, so the page can't send your data anywhere
HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy"
  content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>iMessage Wrapped @@YEAR@@</title>
<style>
:root {
  color-scheme: light dark;
  --page: #f9f9f9; --surface: #ffffff; --ink: #191919; --muted: #666666;
  --line: #e7e7e7; --axis: #c2c2c2; --bar: #257de0;
}
@media (prefers-color-scheme: dark) {
  :root {
    --page: #0b0b0b; --surface: #191919; --ink: #efefef; --muted: #9c9c9c;
    --line: #303030; --axis: #474747; --bar: #338ced;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--ink);
  font: 15px/1.45 system-ui, -apple-system, sans-serif; }
main { max-width: 1080px; margin: 0 auto; padding: 40px 20px; }
h1 { margin: 0; font-size: 34px; line-height: 1.2; }
h2 { margin: 0; font-size: 17px; }
p { margin: 0; }
.note { color: var(--muted); }
.grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; margin-top: 24px; }
.grid > * { background: var(--surface); border: 1px solid var(--line); border-radius: 12px; padding: 20px; }
.wide { grid-column: 1 / -1; }
.card { padding: 0 !important; border: 0 !important; overflow: hidden; line-height: 0; }
.card svg { width: 100%; height: auto; }
.tiles { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 24px 16px; align-content: center; }
.tiles div:first-child { grid-column: 1 / -1; }
.tiles dt { color: var(--muted); }
.tiles dd { margin: 0; }
.tiles .value { font-size: 28px; font-weight: 600; line-height: 1.2; }
.tiles div:first-child .value { font-size: 60px; }
dl { margin: 0; }
.rows { margin-top: 16px; display: grid; gap: 10px; }
.row .text { display: flex; justify-content: space-between; gap: 12px; }
.row .name { overflow-wrap: anywhere; }
.row .count, td.num { font-variant-numeric: tabular-nums; white-space: nowrap; }
.bar { height: 8px; margin-top: 3px; min-width: 2px; background: var(--bar); border-radius: 0 4px 4px 0; }
.columns { display: flex; align-items: flex-end; gap: 2px; height: 190px; margin-top: 16px;
  border-bottom: 1px solid var(--axis); }
.column { flex: 1; min-width: 0; height: 100%; display: flex; flex-direction: column; justify-content: flex-end;
  align-items: center; outline: none; }
.column i { width: 100%; max-width: 24px; background: var(--bar); border-radius: 4px 4px 0 0; }
.column:hover i, .column:focus i { filter: brightness(1.2); }
.column:focus-visible { outline: 2px solid var(--ink); outline-offset: -2px; }
.cap { font-size: 13px; white-space: nowrap; }
.ticks { display: flex; gap: 2px; color: var(--muted); font-size: 12px; }
.ticks span { flex: 1; text-align: center; white-space: nowrap; width: 0; }
.ticks.hours span { text-align: left; overflow: visible; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; margin-top: 12px; }
th, td { padding: 6px 8px 6px 0; text-align: left; border-bottom: 1px solid var(--line); }
th { color: var(--muted); font-weight: 400; }
.num { text-align: right; }
details { margin-top: 14px; }
summary { color: var(--muted); cursor: pointer; }
.months { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 24px; margin-top: 16px; }
h3 { margin: 0; font-size: 15px; }
#tip { position: fixed; display: none; pointer-events: none; padding: 6px 10px; border-radius: 6px;
  background: var(--ink); color: var(--surface); font-size: 13px; }
footer { margin-top: 24px; color: var(--muted); }
@media (max-width: 720px) { .grid { grid-template-columns: minmax(0, 1fr); } }
@media print { .grid > * { break-inside: avoid; } }
</style>
</head>
<body>
<main>
<h1>iMessage Wrapped @@YEAR@@</h1>
<p class="note">This page has contact names in it, so keep it to yourself. Share the card instead.</p>
<div class="grid">
@@BODY@@
</div>
<footer>Made on this Mac from your Messages history, @@MADE@@.</footer>
</main>
<div id="tip" role="status"></div>
<script>
const tip = document.getElementById("tip");
function show(event) {
  const column = event.target.closest(".column");
  tip.style.display = column ? "block" : "none";
  if (!column) return;
  tip.textContent = column.getAttribute("aria-label");
  const box = column.lastElementChild.getBoundingClientRect();
  const left = box.left + box.width / 2 - tip.offsetWidth / 2;
  tip.style.left = Math.max(4, Math.min(left, innerWidth - tip.offsetWidth - 4)) + "px";
  tip.style.top = Math.max(4, box.top - tip.offsetHeight - 28) + "px";
}
document.addEventListener("pointerover", show);
document.addEventListener("focusin", show);
document.addEventListener("focusout", () => { tip.style.display = "none"; });
document.addEventListener("scroll", () => { tip.style.display = "none"; });
</script>
</body>
</html>
"""


def html_table(header, rows):
    """A table whose first column is text and the rest are numbers. Escapes every cell."""
    def line(tag, cells):
        return "<tr>" + "".join(
            f'<{tag}{" class=num" if i else ""}>{html.escape(str(cell))}</{tag}>'
            for i, cell in enumerate(cells)) + "</tr>"
    body = "".join(line("td", row) for row in rows)
    return f'<div class="scroll"><table><thead>{line("th", header)}</thead><tbody>{body}</tbody></table></div>'


def html_bars(rows):
    """Horizontal bars. rows is [(name, number, text)]."""
    most = max(number for _, number, _ in rows) or 1
    return '<div class="rows">' + "".join(
        f'<div class="row"><div class="text"><span class="name">{html.escape(name)}</span>'
        f'<span class="count">{html.escape(text)}</span></div>'
        f'<div class="bar" style="width:{100 * number / most:.1f}%"></div></div>'
        for name, number, text in rows) + "</div>"


def html_columns(rows, ticks, unit, kind=""):
    """Vertical bars with the highest labeled, plus a table. rows is [(label, count)]."""
    most = max(cnt for _, cnt in rows)
    peak = [cnt for _, cnt in rows].index(most)
    columns = "".join(
        f'<div class="column" tabindex="0" role="img" aria-label="{label}: {cnt:,} {unit}">'
        + (f'<span class="cap">{cnt:,}</span>' if i == peak else "")
        + f'<i style="height:{85 * cnt / most:.1f}%"></i></div>'
        for i, (label, cnt) in enumerate(rows))
    labels = "".join(f"<span>{tick}</span>" for tick in ticks)
    table = html_table(["", unit.capitalize()], [(label, f"{cnt:,}") for label, cnt in rows])
    return (f'<div class="columns">{columns}</div><div class="ticks {kind}" aria-hidden="true">{labels}</div>'
            f"<details><summary>Show as a table</summary>{table}</details>")


def build_html(stats, card_svg):
    """The full report as one HTML page that loads nothing from the internet."""
    sections = []

    def section(title, content, note="", wide=False):
        note = f'<p class="note">{html.escape(note)}</p>' if note else ""
        sections.append(f'<section{" class=wide" if wide else ""}><h2>{html.escape(title)}</h2>{note}{content}</section>')

    def ranking(title, rows, note=""):
        if rows:
            section(title, html_bars([(name, cnt, f"{cnt:,}") for name, cnt in rows]), note)

    change = stats["change"]
    changes = dict(change["changes"]) if change else {}
    tiles = "".join(
        f'<div><dt>{label}</dt><dd class="value">{value:,}</dd>'
        + (f'<dd class="note">{changes[key]} from {change["year"]}</dd>' if key in changes else "")
        + "</div>"
        for label, key, value in [
            ("Messages", "Total", stats["total"]),
            ("Sent", "Sent", stats["sent"]),
            ("Received", "Received", stats["received"]),
            ("Reactions given", "Reactions given", stats["reactions_given"]),
            ("Reactions received", "", stats["reactions_received"]),
        ])
    compared = f'<p class="note wide">Compared with {change["year"]}{change["notes"]}</p>' if change and change["notes"] else ""
    sections.append(f'<div class="card">{card_svg}</div><dl class="tiles">{tiles}{compared}</dl>')

    section("Messages by month", html_columns(stats["months"], MONTHS, "messages"), wide=True)
    if stats["sent"]:
        hours = [(format_hour(hour), cnt) for hour, cnt in enumerate(stats["hourly"])]
        ticks = [label if hour % 6 == 0 else "" for hour, (label, _) in enumerate(hours)]
        section("When you text", html_columns(hours, ticks, "sent", "hours"),
                texting_style(stats["hourly"]), wide=True)

    ranking("Most texted", stats["top_contacts"], "One-on-one chats")
    ranking("Busiest groups", stats["groups"])
    if stats["streaks"]:
        section("Longest streaks", html_bars([
            (f"{name} ({first:%b %d} – {last:%b %d})", length, f"{length} days")
            for name, length, first, last in stats["streaks"]]), "Days in a row you both texted")
    section("Blue and green bubbles", html_bars([
        (service, cnt, f"{cnt:,} ({100 * cnt / stats['total']:.1f}%)")
        for service, cnt in stats["bubbles"]]), "iMessage is blue. SMS and RCS are green.")
    if stats["conversations"]:
        section("Who texts first, and who replies faster", html_table(
            ["", "You start", "They start", "Your reply", "Their reply"],
            [(row["name"], f"{row['starts']['You']:,}", f"{row['starts']['Them']:,}",
              row["replies"].get("You", "—"), row["replies"].get("Them", "—"))
             for row in stats["conversations"]]),
            "A conversation starts after 8 quiet hours. Reply times are medians, within 8 hours.", wide=True)
    skipped = describe_skipped(stats["emoji_skipped"]) if stats["emoji_skipped"] else ""
    ranking("Your most-used emoji", stats["top_emoji"], f"In messages you sent. {skipped}".strip())
    ranking("Top reactions", stats["top_reactions"], "From everyone")
    ranking("Your reaction style", stats["reaction_style"])
    ranking("Your custom reactions", stats["custom_reactions"])
    ranking("Top green bubble contacts", stats["green_contacts"], "Consider Signal!")
    if stats["contacts_by_month"]:
        months = "".join(
            f"<div><h3>{month}</h3>{html_table(['', 'Messages'], [(name, f'{cnt:,}') for name, cnt in top])}</div>"
            for month, top in stats["contacts_by_month"])
        section("Most texted by month", f'<details><summary>Show every month</summary><div class="months">{months}</div></details>',
                "One-on-one chats", wide=True)

    page = HTML_PAGE.replace("@@YEAR@@", str(stats["year"]))
    page = page.replace("@@MADE@@", datetime.now().strftime("%Y-%m-%d %H:%M"))
    return page.replace("@@BODY@@", "\n".join(sections))


def write_html(page, year, filename=None):
    """Save the report page, readable only by this user because it has contact names."""
    target = Path(filename or f"imessage-wrapped-{year}.html")
    target.touch(mode=0o600)
    target.chmod(0o600)
    target.write_text(page, encoding="utf-8")
    print(f"\n🌐 Report page saved to {target}")
    print(f"   Open it with: open {shlex.quote(str(target))}")


def database_state(path):
    """
    Whether a database is "ok", "denied", "missing" or "unreadable" (there,
    but not a database). Path.exists() can't tell denied from missing: without
    access, newer Python versions say it's missing.
    """
    try:
        with open(path, "rb") as f:
            f.read(1)
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        finally:
            db.close()
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except (PermissionError, sqlite3.OperationalError):
        return "denied"
    except (OSError, sqlite3.DatabaseError):
        return "unreadable"
    return "ok"


def contacts_state():
    """Like database_state, for every Contacts source together."""
    folder = CONTACTS_DB_PATH.parent
    paths = [CONTACTS_DB_PATH]
    try:
        paths += [source / CONTACTS_DB_PATH.name for source in (folder / "Sources").iterdir()]
    except (FileNotFoundError, NotADirectoryError):
        pass
    except PermissionError:
        return "denied"
    states = {database_state(path) for path in paths}
    return next((s for s in ("denied", "ok", "unreadable") if s in states), "missing")


def check_access(year=None):
    """What the Mac app needs to know before it makes a report. Has no names or messages."""
    result = {"messages": database_state(DB_PATH), "contacts": contacts_state(), "years": []}
    streak = False
    if result["messages"] == "ok":
        db = get_db()
        cur = db.cursor()
        hide_self_chats(cur)
        cur.execute(f"""
            SELECT DISTINCT CAST(strftime('%Y', {LOCAL_TIME}) AS INTEGER) AS year
            FROM counted_message WHERE {IS_MESSAGE} ORDER BY year
        """)
        result["years"] = [row[0] for row in cur.fetchall()]
        if year in result["years"]:
            # Same names as the report, which uses every source it can read
            messages = get_direct_messages(cur, year, load_contacts())
            streak = bool(get_streaks([m for m in messages if m.local.year == year]))
        db.close()
    if year is not None:
        result["streak"] = streak
    return result


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if "--check" in args:
        args.remove("--check")
        print(json.dumps(check_access(int(args[0]) if args else None)))
        return
    streak_name = pop_streak_name(args)
    csv_export, csv_filename = pop_flag(args, "--csv")
    card_export, card_filename = pop_flag(args, "--card")
    html_export, html_filename = pop_flag(args, "--html")
    if streak_name and not (card_export or html_export):
        sys.exit("❌ --streak-name only changes the card, so use it with --card or --html")
    year = int(args[0]) if args else datetime.now().year - 1

    print(f"\n🎁 iMessage Wrapped {year}\n")
    print("=" * 40)

    db = get_db()
    cur = db.cursor()
    hide_self_chats(cur)
    stats = collect_stats(cur, year)
    db.close()

    if stats is None:
        print(f"No messages found for {year}.")
        print("Try a different year: python3 imessage-wrapped.py 2024")
        sys.exit(0)

    print_report(stats)
    if csv_export:
        write_csv(build_csv_rows(stats), year, csv_filename)
    if card_export or html_export:
        if streak_name and not stats["streaks"]:
            print(f"\n⚠️  There's no streak in {year}, so --streak-name wasn't used.")
        card = build_card(stats, streak_name)
        if card_export:
            write_card(card, year, card_filename)
        if html_export:
            write_html(build_html(stats, card), year, html_filename)


if __name__ == "__main__":
    main()
