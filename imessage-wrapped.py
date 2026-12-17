#!/usr/bin/env python3
"""
iMessage Wrapped — Your year in emoji and reactions

Usage: python3 imessage-wrapped.py [year] [--csv [filename.csv]] [--card [filename.png]]
Default: Current year - 1

Requires: Full Disk Access for Terminal
(System Settings → Privacy & Security → Full Disk Access)
"""

import csv
import glob
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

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


DB_PATH = Path.home() / "Library/Messages/chat.db"
CONTACTS_DB_PATH = Path.home() / "Library/Application Support/AddressBook/AddressBook-v22.abcddb"

# iMessage stores dates as nanoseconds since 2001-01-01
APPLE_EPOCH_OFFSET = 978307200

# SQL expression for a message's date and time in this Mac's time zone
LOCAL_TIME = f"datetime(date/1000000000 + {APPLE_EPOCH_OFFSET}, 'unixepoch', 'localtime')"

# Codes 2000-2007 add a reaction. 3000-3007 record that one was removed.
IS_REACTION = "associated_message_type BETWEEN 2000 AND 2007"

# chat.style for one-on-one chats
DIRECT_CHAT = 45

GREEN_SERVICES = ("SMS", "RCS")

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Texting style by the hours you send the most per hour
TEXTING_STYLES = [
    ("🌅 Early bird", range(5, 9)),
    ("☀️ Daytime texter", range(9, 17)),
    ("🌆 Evening texter", range(17, 22)),
    ("🦉 Night owl", [22, 23, 0, 1, 2, 3, 4]),
]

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

def date_filter(year):
    """SQL WHERE clause for filtering by year."""
    return f"""
        {LOCAL_TIME} >= '{year}-01-01'
        AND {LOCAL_TIME} < '{year + 1}-01-01'
    """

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


def get_direct_messages(cur, year, contacts):
    """One-on-one messages for the year in time order, each counted once."""
    cur.execute(f"""
        SELECT m.ROWID, h.id, m.is_from_me, {LOCAL_TIME}, m.service
        FROM message m
        JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
        JOIN chat c ON cmj.chat_id = c.ROWID
        JOIN chat_handle_join chj ON c.ROWID = chj.chat_id
        JOIN handle h ON chj.handle_id = h.ROWID
        WHERE {date_filter(year)} AND m.associated_message_type = 0 AND c.style = {DIRECT_CHAT}
        ORDER BY m.date, m.ROWID
    """)
    messages = {}
    for row_id, address, sent, local, service in cur.fetchall():
        if row_id not in messages:
            messages[row_id] = DirectMessage(
                get_contact_name(address, contacts), bool(sent),
                datetime.fromisoformat(local), service)
    return list(messages.values())


def write_csv(csv_rows, year, filename=None):
    """Write collected stats to a CSV file."""
    filename = filename or f"imessage-wrapped-{year}.csv"
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Section", "Label", "Value"])
        writer.writerows(csv_rows)
    print(f"\n📄 CSV saved to {filename}")


def format_hour(hour):
    """12-hour label, e.g. 0 -> 12 AM, 15 -> 3 PM."""
    return f"{hour % 12 or 12} {'AM' if hour < 12 else 'PM'}"


def get_hourly_sent(cur, year):
    """Messages you sent in each local hour of the day, as a 24-item list."""
    cur.execute(f"""
        SELECT CAST(strftime('%H', {LOCAL_TIME}) AS INTEGER) as hour, COUNT(*)
        FROM message
        WHERE {date_filter(year)} AND associated_message_type = 0 AND is_from_me = 1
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
    Build the shareable card. It must never include contact names.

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
    text(100, 465, 42, caption)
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
    csv_export, csv_filename = pop_flag(args, "--csv")
    card_export, card_filename = pop_flag(args, "--card")
    year = int(args[0]) if args else datetime.now().year - 1

    print(f"\n🎁 iMessage Wrapped {year}\n")
    print("=" * 40)

    db = get_db()
    cur = db.cursor()

    csv_rows = []
    direct = get_direct_messages(cur, year, load_contacts())

    # --- Message counts ---
    cur.execute(f"""
        SELECT
            COUNT(*) as total,
            SUM(CASE WHEN is_from_me = 1 THEN 1 ELSE 0 END) as sent,
            SUM(CASE WHEN is_from_me = 0 THEN 1 ELSE 0 END) as received
        FROM message
        WHERE {date_filter(year)} AND associated_message_type = 0
    """)
    total, sent, received = cur.fetchone()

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
    cur.execute(f"""
        SELECT
            SUM(CASE WHEN is_from_me = 1 THEN 1 ELSE 0 END) as given,
            SUM(CASE WHEN is_from_me = 0 THEN 1 ELSE 0 END) as received
        FROM message
        WHERE {date_filter(year)} AND {IS_REACTION}
    """)
    given, got = cur.fetchone()
    given = given or 0
    got = got or 0

    print(f"\n💬 Reactions")
    print(f"   Given:    {given:,}")
    print(f"   Received: {got:,}")
    csv_rows += [
        ("Reactions", "Given", given),
        ("Reactions", "Received", got),
    ]

    # --- Your tapback style (given) ---
    print(f"\n🏆 Your Reaction Style")
    cur.execute(f"""
        SELECT associated_message_type, COUNT(*) as cnt
        FROM message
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
        FROM message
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
        FROM message
        WHERE {date_filter(year)} AND associated_message_type = 0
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
        FROM message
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
        FROM message
        WHERE {date_filter(year)} AND associated_message_type = 0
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
            headline = (streaks[0][1], "days in a row texting the same person")
            stats = [("Messages", f"{total:,}")]
        else:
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
        svg = build_card_svg(year, headline, stats, reaction_style)
        write_card(svg, year, card_filename)

    db.close()

if __name__ == "__main__":
    main()
