#!/usr/bin/env python3
"""
iMessage Wrapped — Your year in emoji and reactions

Usage: python3 imessage-wrapped.py [year] [--csv [filename.csv]] [--card [filename.png]]
Default: Current year - 1

Requires: Full Disk Access for Terminal
(System Settings → Privacy & Security → Full Disk Access)
"""

import csv
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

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

@lru_cache(maxsize=None)
def get_contact_name(contact_id):
    """
    Look up a contact's name from the Contacts database.
    Falls back to the contact_id (phone/email) if not found.
    """
    # Try multiple common Contacts database locations
    contacts_paths = [
        CONTACTS_DB_PATH,
        Path.home() / "Library/Application Support/AddressBook/Sources/*/AddressBook-v22.abcddb"
    ]

    for path_pattern in contacts_paths:
        # Handle glob patterns
        if '*' in str(path_pattern):
            import glob
            matching_paths = glob.glob(str(path_pattern))
            paths_to_try = [Path(p) for p in matching_paths]
        else:
            paths_to_try = [path_pattern]

        for contacts_path in paths_to_try:
            if not contacts_path.exists():
                continue

            try:
                contacts_db = sqlite3.connect(f"file:{contacts_path}?mode=ro", uri=True)
                cur = contacts_db.cursor()

                # Normalize the contact_id for comparison
                normalized_id = contact_id.strip()
                if normalized_id.startswith('+'):
                    # Try with and without country code
                    search_patterns = [normalized_id, normalized_id[1:], normalized_id[2:]]
                else:
                    search_patterns = [normalized_id]

                # Also add a digits-only pattern to handle formatted numbers like (503) 555-1234
                digits_only = ''.join(filter(str.isdigit, normalized_id))
                if digits_only and digits_only not in search_patterns:
                    if len(digits_only) == 11 and digits_only.startswith('1'):
                        search_patterns.extend([digits_only, digits_only[1:]])
                    else:
                        search_patterns.append(digits_only)

                # Query the Contacts database for a matching phone number or email
                for pattern in search_patterns:
                    cur.execute("""
                        SELECT ZABCDRECORD.ZFIRSTNAME, ZABCDRECORD.ZLASTNAME
                        FROM ZABCDRECORD
                        JOIN ZABCDPHONENUMBER ON ZABCDRECORD.Z_PK = ZABCDPHONENUMBER.ZOWNER
                        WHERE REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
                            ZABCDPHONENUMBER.ZFULLNUMBER,
                            ' ', ''), '-', ''), '(', ''), ')', ''), '+', '') LIKE ?
                        LIMIT 1
                    """, (f"%{pattern}%",))
                    result = cur.fetchone()

                    if not result:
                        # Try email lookup
                        cur.execute("""
                            SELECT ZABCDRECORD.ZFIRSTNAME, ZABCDRECORD.ZLASTNAME
                            FROM ZABCDRECORD
                            JOIN ZABCDEMAILADDRESS ON ZABCDRECORD.Z_PK = ZABCDEMAILADDRESS.ZOWNER
                            WHERE ZABCDEMAILADDRESS.ZADDRESS = ?
                            LIMIT 1
                        """, (pattern,))
                        result = cur.fetchone()

                    if result:
                        first_name, last_name = result
                        contacts_db.close()
                        # Build full name
                        parts = [p for p in [first_name, last_name] if p]
                        return " ".join(parts) if parts else contact_id

                contacts_db.close()
            except (sqlite3.OperationalError, sqlite3.DatabaseError):
                # Database access failed, continue to next path
                continue

    # Return original contact_id if no name found
    return contact_id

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


def get_streaks(cur, year, limit=5):
    """
    Longest daily streaks in one-on-one chats: [(name, length, first day, last day)].
    A day counts only if you both sent a message, so automated texts don't qualify.
    """
    cur.execute(f"""
        SELECT h.id, date({LOCAL_TIME}) as day
        FROM message m
        JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
        JOIN chat_handle_join chj ON cmj.chat_id = chj.chat_id
        JOIN handle h ON chj.handle_id = h.ROWID
        WHERE {date_filter(year)}
        AND m.associated_message_type = 0
        AND cmj.chat_id IN (
            SELECT chat_id FROM chat_handle_join GROUP BY chat_id HAVING COUNT(*) = 1
        )
        GROUP BY h.id, day
        HAVING MIN(m.is_from_me) = 0 AND MAX(m.is_from_me) = 1
    """)
    # Merge by name so someone's phone number and email count as one person
    days = defaultdict(set)
    for contact, day in cur.fetchall():
        days[get_contact_name(contact)].add(date.fromisoformat(day))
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
        WHERE {date_filter(year)} AND associated_message_type >= 2000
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
        AND associated_message_emoji IS NOT NULL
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
        print(f"   Busiest hour: {format_hour(peak)}  ({hourly[peak]:,} sent)")
        print(f"   {spark}")
        print(f"   12a   6a    12p   6p")
        for hour, cnt in enumerate(hourly):
            csv_rows.append(("Sent by Hour", format_hour(hour), cnt))

    # --- Streaks ---
    streaks = get_streaks(cur, year)
    if streaks:
        print(f"\n🔥 Longest Streaks (days in a row you both texted)")
        for name, length, first, last in streaks:
            print(f"   {name}  {length} days  ({first:%b %d} – {last:%b %d})")
            csv_rows.append(("Streaks (days)", name, length))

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
        WHERE {date_filter(year)} AND associated_message_type >= 2000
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
        SELECT
            service,
            COUNT(*) as cnt
        FROM message
        WHERE {date_filter(year)} AND associated_message_type = 0
        AND service IS NOT NULL
        GROUP BY service
        ORDER BY cnt DESC
    """)
    bubble_rows = cur.fetchall()
    if bubble_rows:
        print(f"\n🔵🟢 Blue vs Green Bubbles")
        bubble_data = {row[0]: row[1] for row in bubble_rows}
        bubble_total = sum(bubble_data.values())
        imessage_cnt = bubble_data.get("iMessage", 0)
        sms_cnt = bubble_data.get("SMS", 0)
        imessage_pct = 100 * imessage_cnt / bubble_total if bubble_total else 0
        sms_pct = 100 * sms_cnt / bubble_total if bubble_total else 0
        print(f"   🔵 iMessage (blue):      {imessage_cnt:,}  ({imessage_pct:.1f}%)")
        print(f"   🟢 SMS/Android (green):  {sms_cnt:,}  ({sms_pct:.1f}%)")

    # --- Top green bubble contacts ---
    cur.execute(f"""
        SELECT
            h.id as contact,
            COUNT(*) as cnt
        FROM message m
        JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
        JOIN chat c ON cmj.chat_id = c.ROWID
        JOIN chat_handle_join chj ON c.ROWID = chj.chat_id
        JOIN handle h ON chj.handle_id = h.ROWID
        WHERE {date_filter(year)}
        AND m.associated_message_type = 0
        AND m.service = 'SMS'
        GROUP BY h.id
        ORDER BY cnt DESC
        LIMIT 10
    """)
    green_contacts = cur.fetchall()
    if green_contacts:
        print(f"\n📲 Top Green Bubble Contacts (consider Signal! 😎)")
        for contact, cnt in green_contacts:
            name = get_contact_name(contact)
            print(f"   {name}  {cnt:,}")

    # --- Top 10 most texted contacts (yearly) ---
    print(f"\n👥 Top 10 Most Texted")
    cur.execute(f"""
        SELECT
            h.id as contact,
            COUNT(*) as cnt
        FROM message m
        JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
        JOIN chat c ON cmj.chat_id = c.ROWID
        JOIN chat_handle_join chj ON c.ROWID = chj.chat_id
        JOIN handle h ON chj.handle_id = h.ROWID
        WHERE {date_filter(year)} AND m.associated_message_type = 0
        GROUP BY h.id
        ORDER BY cnt DESC
        LIMIT 10
    """)
    top_contacts = cur.fetchall()
    if top_contacts:
        for contact, cnt in top_contacts:
            name = get_contact_name(contact)
            print(f"   {name}  {cnt:,}")
            csv_rows.append(("Top Contacts", name, cnt))
    else:
        print("   (no contact data available)")

    # --- Top 10 most texted by month ---
    print(f"\n📅 Top 10  Most Texted by Month")
    for i, month_name in enumerate(MONTHS, 1):
        month_str = f"{i:02d}"
        cur.execute(f"""
            SELECT
                h.id as contact,
                COUNT(*) as cnt
            FROM message m
            JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
            JOIN chat c ON cmj.chat_id = c.ROWID
            JOIN chat_handle_join chj ON c.ROWID = chj.chat_id
            JOIN handle h ON chj.handle_id = h.ROWID
            WHERE {date_filter(year)}
            AND m.associated_message_type = 0
            AND strftime('%m', {LOCAL_TIME}) = '{month_str}'
            GROUP BY h.id
            ORDER BY cnt DESC
            LIMIT 10
        """)
        month_data = cur.fetchall()
        if month_data:
            print(f"\n   {month_name}:")
            for contact, cnt in month_data:
                name = get_contact_name(contact)
                print(f"      {name}  {cnt:,}")
                csv_rows.append((f"Top Contacts by Month", f"{month_name} - {name}", cnt))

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
