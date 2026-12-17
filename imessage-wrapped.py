#!/usr/bin/env python3
"""
iMessage Wrapped — Your year in emoji and reactions

Usage: python3 imessage-wrapped.py [year] [--csv [filename.csv]] [--card [filename.png]]
       [--streak-name NAME]
Default: Current year - 1

Requires: Full Disk Access for Terminal
(System Settings → Privacy & Security → Full Disk Access)
"""

import csv
import glob
import re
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
        if not Path(path).exists():
            continue
        try:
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
        except sqlite3.DatabaseError:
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


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    streak_name = pop_streak_name(args)
    csv_export, csv_filename = pop_flag(args, "--csv")
    card_export, card_filename = pop_flag(args, "--card")
    if streak_name and not card_export:
        sys.exit("❌ --streak-name only changes the card, so use it with --card")
    year = int(args[0]) if args else datetime.now().year - 1

    print(f"\n🎁 iMessage Wrapped {year}\n")
    print("=" * 40)

    db = get_db()
    cur = db.cursor()
    hide_self_chats(cur)

    csv_rows = []
    contacts = load_contacts()
    timeline = get_direct_messages(cur, year, contacts)
    direct = [m for m in timeline if m.local.year == year]

    # --- Message counts ---
    totals = get_totals(cur, f"{year}-01-01", f"{year + 1}-01-01")
    total, sent, received, given, got = totals

    if total == 0:
        print(f"No messages found for {year}.")
        print("Try a different year: python3 imessage-wrapped.py 2024")
        db.close()
        sys.exit(0)

    print(f"\n📱 Messages")
    print(f"   Total:    {total:,}")
    print(f"   Sent:     {sent:,}")
    print(f"   Received: {received:,}")
    csv_rows += [
        ("Messages", "Total", total),
        ("Messages", "Sent", sent),
        ("Messages", "Received", received),
    ]

    # --- Reaction counts ---
    print(f"\n💬 Reactions")
    print(f"   Given:    {given:,}")
    print(f"   Received: {got:,}")
    csv_rows += [
        ("Reactions", "Given", given),
        ("Reactions", "Received", got),
    ]

    # --- Change from the previous year ---
    last_year, now = year - 1, datetime.now()
    in_progress = year == now.year
    end = f"{last_year}-{now:%m-%d %H:%M:%S}" if in_progress else f"{year}-01-01"
    previous = get_totals(cur, f"{last_year}-01-01", end)
    if previous[0]:
        cur.execute(f"SELECT MIN({LOCAL_TIME}) FROM counted_message WHERE {date_filter(last_year)}")
        first = datetime.fromisoformat(cur.fetchone()[0])
        notes = ["same dates"] if in_progress else []
        if first.month > 1:
            notes.append(f"partial: {last_year} messages start {first:%b %d}")
        print(f"\n📊 Compared with {last_year}" + (f" ({', '.join(notes)})" if notes else ""))
        for label, current, before in zip(
                ["Total", "Sent", "Received", "Reactions given"], totals, previous):
            change = format_change(current, before)
            print(f"   {label + ':':<17}{change}")
            csv_rows.append((f"Change from {last_year}", label, change))

    # --- Your tapback style (given) ---
    print(f"\n🏆 Your Reaction Style")
    cur.execute(f"""
        SELECT associated_message_type, COUNT(*) as cnt
        FROM counted_message
        WHERE {date_filter(year)}
        AND associated_message_type BETWEEN 2000 AND 2005
        AND is_from_me = 1
        GROUP BY associated_message_type
        ORDER BY cnt DESC
    """)
    reaction_style = [(TAPBACKS.get(code, "?"), cnt) for code, cnt in cur.fetchall()]
    if reaction_style:
        for emoji, cnt in reaction_style:
            print(f"   {emoji}  {cnt:,}")
            csv_rows.append(("Reaction Style", emoji, cnt))
    else:
        print("   (no reactions given)")

    # --- Custom emoji reactions (given) ---
    cur.execute(f"""
        SELECT associated_message_emoji, COUNT(*) as cnt
        FROM counted_message
        WHERE {date_filter(year)}
        AND {IS_REACTION} AND associated_message_emoji IS NOT NULL
        AND is_from_me = 1
        GROUP BY associated_message_emoji
        ORDER BY cnt DESC
        LIMIT 10
    """)
    customs = cur.fetchall()
    if customs:
        print(f"\n🎯 Your Custom Reactions")
        for emoji, cnt in customs:
            print(f"   {emoji}  {cnt}")
            csv_rows.append(("Custom Reactions", emoji, cnt))

    # --- Monthly volume ---
    print(f"\n📈 Messages by Month")
    cur.execute(f"""
        SELECT
            strftime('%m', {LOCAL_TIME}) as month,
            COUNT(*) as cnt
        FROM counted_message
        WHERE {date_filter(year)} AND {IS_MESSAGE}
        GROUP BY month
        ORDER BY month
    """)
    data = {row[0]: row[1] for row in cur.fetchall()}
    max_cnt = max(data.values()) if data else 1

    for i, name in enumerate(MONTHS, 1):
        cnt = data.get(f"{i:02d}", 0)
        bar = "█" * int(20 * cnt / max_cnt) if cnt else ""
        print(f"   {name}  {bar} {cnt:,}")
        csv_rows.append(("Messages by Month", name, cnt))

    # --- Time of day (sent) ---
    hourly = get_hourly_sent(cur, year)
    if sent:
        peak = hourly.index(max(hourly))
        spark = "".join("▁▂▃▄▅▆▇█"[round(7 * cnt / hourly[peak])] for cnt in hourly)
        print(f"\n⏰ When You Text")
        print(f"   {texting_style(hourly)}")
        csv_rows.append(("Texting Style", "Style", texting_style(hourly)))
        print(f"   Busiest hour: {format_hour(peak)}  ({hourly[peak]:,} sent)")
        print(f"   {spark}")
        print(f"   12a   6a    12p   6p")
        for hour, cnt in enumerate(hourly):
            csv_rows.append(("Sent by Hour", format_hour(hour), cnt))

    # --- Streaks ---
    streaks = get_streaks(direct)
    if streaks:
        print(f"\n🔥 Longest Streaks (days in a row you both texted)")
        for name, length, first, last in streaks:
            print(f"   {name}  {length} days  ({first:%b %d} – {last:%b %d})")
            csv_rows.append(("Streaks (days)", name, length))
            csv_rows.append(("Streak Dates", name, f"{first} to {last}"))

    # --- Conversations ---
    people = get_conversations(timeline, year)
    if people:
        closest = [name for name, _ in Counter(m.person for m in direct).most_common() if name in people]
        rows = [("Overall", combine_conversations(people.values()))]
        rows += [(name, people[name]) for name in closest[:5]]
        print(f"\n👋 Who Texts First (first message after 8+ quiet hours)")
        for name, person in rows:
            print(f"   {name}:  you {person.starts[True]:,}, them {person.starts[False]:,}")
            for side, sent_by_me in (("You", True), ("Them", False)):
                csv_rows.append(("Conversations Started (after 8 quiet hours)",
                                 f"{name} - {side}", person.starts[sent_by_me]))
        print(f"\n⚡ Median Reply Time (replies within 8 hours)")
        for name, person in rows:
            times = {side: format_duration(median(person.replies[sent_by_me]))
                     for side, sent_by_me in (("You", True), ("Them", False))
                     if person.replies[sent_by_me]}
            print(f"   {name}:  you {times.get('You', '—')}, them {times.get('Them', '—')}")
            for side, duration in times.items():
                csv_rows.append(("Median Reply Time (within 8 hours)", f"{name} - {side}", duration))

    # --- Emoji in sent messages ---
    top_emoji, skipped = get_top_emoji(cur, year)
    if top_emoji or skipped:
        print(f"\n😀 Your Most-Used Emoji (in messages)")
        for emoji, cnt in top_emoji:
            print(f"   {emoji}  {cnt:,}")
            csv_rows.append(("Top Emoji", emoji, cnt))
        if skipped:
            print(f"   ({skipped:,} message{'s' if skipped != 1 else ''} couldn't be read)")
            csv_rows.append(("Emoji Messages Skipped", "Count", skipped))

    # --- Top reactions overall ---
    print(f"\n🌟 Top Reactions (All)")
    cur.execute(f"""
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
    for emoji, cnt in cur.fetchall():
        print(f"   {emoji}  {cnt:,}")
        csv_rows.append(("Top Reactions", emoji, cnt))

    # --- Blue vs Green Bubbles ---
    cur.execute(f"""
        SELECT COALESCE(NULLIF(service, ''), 'Unknown') as bubble, COUNT(*) as cnt
        FROM counted_message
        WHERE {date_filter(year)} AND {IS_MESSAGE}
        GROUP BY bubble
        ORDER BY cnt DESC
    """)
    bubbles = {"iMessage": 0, "SMS": 0, **dict(cur.fetchall())}
    labels = {
        "iMessage": "🔵 iMessage (blue):",
        "SMS": "🟢 SMS (green):",
        "RCS": "🟢 RCS (green):",
    }
    print(f"\n🔵🟢 Blue vs Green Bubbles")
    for service, cnt in bubbles.items():
        print(f"   {labels.get(service, f'⚪ {service}:'):<21} {cnt:,}  ({100 * cnt / total:.1f}%)")
        csv_rows.append(("Bubbles", service, cnt))

    # --- Top green bubble contacts ---
    green_contacts = Counter(m.person for m in direct if m.service in GREEN_SERVICES).most_common(10)
    if green_contacts:
        print(f"\n📲 Top Green Bubble Contacts (consider Signal! 😎)")
        for name, cnt in green_contacts:
            print(f"   {name}  {cnt:,}")
            csv_rows.append(("Top Green Bubble Contacts", name, cnt))

    # --- Busiest groups ---
    groups = get_groups(cur, year, contacts)
    if groups:
        print(f"\n👨‍👩‍👧 Top 10 Busiest Groups")
        for name, cnt in groups:
            print(f"   {name}  {cnt:,}")
            csv_rows.append(("Top Groups", name, cnt))

    # --- Top 10 most texted contacts (yearly) ---
    print(f"\n👥 Top 10 Most Texted (one-on-one)")
    top_contacts = Counter(m.person for m in direct).most_common(10)
    for name, cnt in top_contacts:
        print(f"   {name}  {cnt:,}")
        csv_rows.append(("Top Contacts", name, cnt))
    if not top_contacts:
        print("   (no one-on-one messages)")

    # --- Top 10 most texted by month ---
    if direct:
        print(f"\n📅 Top 10 Most Texted by Month (one-on-one)")
    for i, month_name in enumerate(MONTHS, 1):
        month_contacts = Counter(m.person for m in direct if m.local.month == i).most_common(10)
        if month_contacts:
            print(f"\n   {month_name}:")
        for name, cnt in month_contacts:
            print(f"      {name}  {cnt:,}")
            csv_rows.append(("Top Contacts by Month", f"{month_name} - {name}", cnt))

    print("\n" + "=" * 40)
    print(f"📊 Data from ~/Library/Messages/chat.db")
    print(f"🕐 Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}\n")

    if csv_export:
        write_csv(csv_rows, year, csv_filename)

    if card_export:
        busiest_month = max(range(12), key=lambda i: data.get(f"{i + 1:02d}", 0))
        if streaks:
            headline = (streaks[0][1], f"days in a row texting {streak_name or 'the same person'}")
            stats = [("Messages", f"{total:,}")]
        else:
            if streak_name:
                print(f"\n⚠️  There's no streak in {year}, so --streak-name wasn't used.")
            headline = (f"{total:,}", "messages sent and received")
            stats = []
        stats += [
            ("Sent", f"{sent:,}"),
            ("Received", f"{received:,}"),
            ("Reactions given", f"{given:,}"),
            ("Busiest month", MONTHS[busiest_month]),
        ]
        if sent:
            stats.append(("Busiest hour", format_hour(peak)))
        top_given = Counter(dict(reaction_style)) + Counter(dict(customs))
        svg = build_card_svg(year, headline, stats, top_given.most_common(3))
        write_card(svg, year, card_filename)

    db.close()

if __name__ == "__main__":
    main()
