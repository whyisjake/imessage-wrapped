# 🎁 iMessage Wrapped

Your year in iMessage — emoji, reactions, and messaging stats.

<img width="606" height="930" alt="Screenshot 2026-02-17 at 3 34 01 PM" src="https://github.com/user-attachments/assets/e473dc2b-1d97-44b6-b5d1-9bf82f1754c0" />


## Quick Start

```bash
# Clone the repo
git clone https://github.com/whyisjake/imessage-wrapped.git
cd imessage-wrapped

# Run it
python3 imessage-wrapped.py
```

## Requirements

- **macOS** (iMessage database only exists on Mac)
- **Python 3** (comes with macOS)
- **Full Disk Access** for your terminal app

### Granting Full Disk Access

1. Open **System Settings** → **Privacy & Security** → **Full Disk Access**
2. Click the `+` button
3. Add your terminal app (Terminal.app, iTerm, Warp, etc.)
4. Restart your terminal

## Usage

```bash
python3 imessage-wrapped.py        # defaults to last year
python3 imessage-wrapped.py 2024   # specific year
python3 imessage-wrapped.py 2023   # any year with data

# Export to CSV (for Excel / Google Sheets)
python3 imessage-wrapped.py --csv                        # saves imessage-wrapped-<year>.csv
python3 imessage-wrapped.py 2024 --csv                   # specific year, default filename
python3 imessage-wrapped.py 2024 --csv my-stats.csv      # specific year and filename

# Make a shareable card (totals only, no names unless you add one)
python3 imessage-wrapped.py --card                       # saves imessage-wrapped-<year>.png
python3 imessage-wrapped.py 2024 --card my-year.png      # specific year and filename
python3 imessage-wrapped.py --card --streak-name Mom     # say who your longest streak is with

# Make a report page with charts, to open in your browser
python3 imessage-wrapped.py --html                       # saves imessage-wrapped-<year>.html
python3 imessage-wrapped.py 2024 --html my-year.html     # specific year and filename

# Check what the script can read, and which years have messages (JSON, no names)
python3 imessage-wrapped.py --check
```

<img width="640" alt="Report page with the card, totals, and charts of messages by month and by hour. The people and numbers are made up." src="docs/images/report-page.png" />

<img width="320" alt="Shareable card for 2025: 113 days in a row texting Mom, 35,216 messages" src="docs/images/card-2025.png" /> <img width="320" alt="Shareable card for 2026: 127 days in a row texting Mom, 35,873 messages" src="docs/images/card-2026.png" />

## What You'll See

- **Total messages** sent and received
- **Reaction counts** — how many you give vs. receive
- **Compared with last year** — how your totals changed, using the same dates if the year isn't over
- **Your reaction style** — are you a 👍 person or a ❤️ person?
- **Custom emoji reactions** (iOS 17+)
- **Monthly message volume** — see your chattiest months
- **When you text** — your busiest hour, and whether you're an early bird or a night owl
- **Longest streaks** — most days in a row that you and someone both texted, in one-on-one chats
- **Who texts first** — how often you start conversations, overall and with your five most-texted people
- **Median reply time** — yours and theirs, overall and for the same five people
- **Most-used emoji** — the top 10 in messages you sent
- **Top reactions overall** — what emoji fly around your conversations
- **Blue vs. green bubbles** — your iMessage, SMS and RCS split, and your top green bubble contacts
- **Top 10 busiest groups** — your most active group chats
- **Top 10 most texted** — your most frequent one-on-one contacts over the year (with names from Contacts if available)
- **Top 10 by month** — see how your top contacts change each month (with names from Contacts if available)
- **Report page** — everything here as charts and tables in your browser, with `--html`
- **Shareable card** — your headline numbers as an image, with `--card`

### How things are counted

- **Contact rankings** count one-on-one chats only. Group messages count toward your totals and the group ranking, not toward each member.
- **Chats with yourself** are left out of every stat.
- **Group events**, such as renames and people joining, aren't counted as messages.
- **People** with several phone numbers or emails in Contacts are combined.
- **A conversation** ends after 8 quiet hours. The next message starts a new one.
- **A reply** is the first message after the other person's, within 8 hours.
- **Who texts first and reply times** only include people who you exchanged messages with that year, so login codes and alerts don't count.

## Privacy

- 🔒 **100% local** — your data never leaves your machine
- 📖 **Read-only** — the script can't modify your messages
- 😀 **Message text is only read to count emoji** — it is never printed, saved or put on the card
- 🌐 **The report page stays on your Mac** — it's a single file that can't load or send anything over the internet
- 📇 **CSV exports and report pages contain contact and group names** — the card doesn't, unless you type a name with `--streak-name`
- 🚫 **No dependencies** — just Python's standard library

## How It Works

Your iMessage history lives in a SQLite database at:

```
~/Library/Messages/chat.db
```

The script queries this database (read-only) to extract stats. Some fun quirks of the schema:

- **Dates** are stored as nanoseconds since January 1, 2001 (Apple's epoch), and the script converts them to your Mac's time zone
- **Reactions** are stored as separate messages with `associated_message_type` codes:
  - 2000 = ❤️ Loved
  - 2001 = 👍 Liked
  - 2002 = 👎 Disliked
  - 2003 = 😂 Laughed
  - 2004 = ‼️ Emphasized
  - 2005 = ❓ Questioned
  - 2006 = custom emoji (iOS 17+), stored in `associated_message_emoji`
  - 3000–3007 = a reaction was removed, so these aren't counted
- **Message text** is often missing from the `text` column on recent macOS versions, and is stored in `attributedBody` instead
- **Chats** have a `style` of 45 for one-on-one and 43 for groups

## Tests

```bash
python3 -m unittest discover -s tests   # uses generated messages, not yours
python3 tests/check_decoder.py          # checks text decoding on your own messages, prints counts only
```

## License

MIT — do whatever you want with it.

## Author

[Jake Spurlock](https://jakespurlock.com) — I built this in 30 minutes after my daughter said "I bet Dad could write this."

Thanks to [@joemcgill](https://github.com/joemcgill) for pushing on it.

Blog post: [I Built My Own iMessage Wrapped](https://jakespurlock.com/2026/02/i-built-my-own-imessage-wrapped-and-so-can-you/)
