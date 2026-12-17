---
title: Accurate Counts and New Stats - Plan
type: feat
date: 2026-12-16
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Accurate Counts and New Stats - Plan

## Goal Capsule

- **Objective:** Someone running iMessage Wrapped can trust its numbers, and learns more about how they text: whom they reply to fastest, who starts conversations, which groups are busiest, and what changed since last year.
- **Means:** Correct the counting rules first, then add stats to the existing single script (KTD1, KTD2).
- **Authority:** Requirements win on behavior, KTDs win on mechanism, and units add only local detail.
- **Execution profile:** Work the units in order. The streaks, time-of-day and card changes already in the working tree are the baseline and must be kept.
- **Stop conditions:** Stop if a change would need a third-party dependency, write to `chat.db`, or send data off the Mac.
- **Finishing:** The implementer runs the test suite. The repo owner runs the script on a real database and decides when to commit and publish.

---

## Product Contract

### Summary

This release fixes four counting errors, then adds year-over-year changes, group rankings, reply times, conversation starters and most-used emoji.
It also adds the project's first automated tests and keeps personal exports out of git.

### Problem Frame

The contact lists credit every group message to every group member.
In a real 2025 run, seven of the top ten green bubble contacts showed exactly 335 messages, which points to one group thread.
The same run listed one person twice in April, left 1,479 messages out of the blue and green totals, and counted rows for removed reactions as reactions given.
New stats built on those rules would repeat the same errors, and the card now makes the numbers easy to share.

### Key Decisions

- **Top contacts count one-on-one chats only, with groups ranked separately** (session-settled: user-approved — chosen over crediting group messages to each member: that inflates everyone in a busy group). Governs R1, R6.
- **Emoji stats may read message text on the Mac** (session-settled: user-approved — chosen over never reading message text: most-used emoji cannot be counted without it). Governs R9, R10.
- **The project stays a single script** (session-settled: user-approved — chosen over a web page or Mac app: it keeps setup to one command). Governs R11.

### Requirements

**Accurate counts**

- R1. Every contact ranking counts only messages from one-on-one chats, and counts each message once.
- R2. A person with several phone numbers or email addresses in Contacts appears once in each ranking.
- R3. The bubble breakdown accounts for every message, with RCS shown as its own green line and any unrecognized service shown by name.
- R4. Reaction totals and rankings exclude rows that record a removed reaction.

**New stats**

- R5. The report shows the change from the previous year for messages, sent, received and reactions given.
- R6. The report ranks the ten busiest group chats by name, or by member names when the group is unnamed.
- R7. The report shows your median reply time and theirs, overall and for your five most-texted people.
- R8. The report shows how often you start conversations compared with the other person, overall and for the same five people.
- R9. The report shows the ten emoji you used most in messages you sent.

**Privacy and compatibility**

- R10. Message text is never printed, exported, logged or placed on the card.
- R11. The tool stays one read-only Python script that uses only the standard library and runs on macOS's built-in Python 3.9.
- R12. The card never shows contact or group names.
- R13. Every stat in the report is also in the CSV, using the existing three columns.
- R14. Default-named card and CSV exports are ignored by git.

### Acceptance Examples

- AE1. **Covers R1, R6.** Given a group of three other people with 30 messages and no one-on-one messages, when the report runs, then the group shows 30 and none of its members appear in Top 10 Most Texted.
- AE2. **Covers R2.** Given one contact with 10 messages by phone number and 5 by email, when the report runs, then that contact appears once with 15.
- AE3. **Covers R4.** Given a 👍 row and a separate removed-❤️ row, when the report runs, then Reactions Given is 1.
- AE4. **Covers R5.** Given no messages in the previous year, when the report runs, then the year-over-year section is left out.
- AE5. **Covers R7, R8.** Given they text at 9:00, you reply at 9:10, and you text again at 21:00, when the report runs, then your reply time is 10 minutes and each of you has started one conversation.

### Success Criteria

- On a real database, the bubble lines add up to the total message count.
- No run of near-identical counts appears in the contact lists because of a shared group chat.

### Scope Boundaries

- No web page, Mac app or interactive interface.
- No sentiment, topic or word analysis of message text.

#### Deferred to Follow-Up Work

- Updating the blog post with the new features and corrected numbers.
- Extra card designs, or new stats on the card.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Fix counts before adding stats.** Reply times, conversation starters and the five-person lists all reuse the corrected one-on-one and identity rules.
- KTD2. **Keep the tool's code in `imessage-wrapped.py` and move argument parsing into `main()`** (session-settled: user-approved — chosen over a web page or Mac app: it keeps setup to one command). Arguments are currently parsed on import, which would make tests read the test runner's arguments. Instantiates R11.
- KTD3. **Identify one-on-one chats with `chat.style = 45` and groups with `43`.** Two independent projects document these values. The current streak query counts chat members instead, which would misread a group that only one other person remains in.
- KTD4. **Use the resolved contact name as the person key, and the normalized address when there is no name.** The same person can have different record IDs in each Contacts source. Two contacts with identical names would merge, which is an accepted limit.
- KTD5. **Match phone numbers on their last ten digits, and require an exact match for shorter numbers.** The current lookup matches any substring, so a short code can pick up the name of someone whose number contains those digits.
- KTD6. **Count reactions only from codes 2000–2007.** Codes 3000–3007 record removals. The `imessage-exporter` source says only the latest state is stored, so ignoring removals should be enough without pairing rows.
- KTD7. **Use one conversation rule: a gap of eight hours or more starts a new conversation.** A reply is the first message after the other person's, inside the same conversation. Using one rule keeps overnight gaps out of reply times and keeps R7 and R8 consistent.
- KTD8. **Read `text` first, then decode `attributedBody`.** On recent macOS versions `text` is usually empty, so reading it alone would miss most messages. Rows that cannot be decoded are counted and reported as skipped, never guessed.
- KTD9. **Test with the standard library's `unittest` and a generated database.** This adds no dependency and keeps real messages out of the repo.

### High-Level Technical Design

```mermaid
flowchart TB
  DB[chat.db, read-only] --> M[Messages in the local-time year]
  M --> T[Totals, bubbles, reactions, hours]
  M --> S{chat.style}
  S -->|45| P[One-on-one messages]
  S -->|43| G[Group ranking]
  C[Contacts] --> N[Person key]
  N --> P
  P --> R[Top contacts and streaks]
  P --> V[Conversations split at 8-hour gaps]
  V --> Y[Reply times and starters]
  M --> X[Sent text, decoded in memory] --> E[Emoji counts]
  T --> O[Terminal and CSV]
  G --> O
  R --> O
  Y --> O
  E --> O
  T --> K[Card: no names]
  R -->|streak length only| K
```

### Assumptions

- RCS messages are stored with the service value `RCS`. This is not confirmed, so R3 prints unknown services by name instead of hiding them.
- Reactions do not count as replies or as conversation starters.
- A group that Messages split across several chat rows is joined by `original_group_id` when that value exists. Older groups without it may appear more than once.

### Risks

- **Rankings will change.** Frequent group members will drop, possibly a lot. The README should explain the new rule.
- **The `attributedBody` format is undocumented by Apple.** U6 checks the decoder against rows that have both columns.
- **Previous-year history may be incomplete** if Messages deletes old messages or the Mac was set up mid-year. U3 labels that case.

### Sources

- [MessageStats](https://github.com/benkoe/MessageStats): chat styles, `original_group_id`, and the `attributedBody` byte layout.
- [ios-backup-parser messages package](https://pkg.go.dev/github.com/novkostya/ios-backup-parser/messages): chat styles, reaction ranges, and the text fallback rule.
- [imessage-exporter `variants.rs`](https://raw.githubusercontent.com/ReagentX/imessage-exporter/develop/imessage-database/src/message_types/variants.rs): only the latest reaction state is stored.
- [datalib PR 467](https://github.com/imbue-ai/datalib/pull/467): most `text` values were empty in a macOS 26 database.

---

## Implementation Units

### U1. Test harness and export hygiene

- **Goal:** Make the script importable and testable, and keep exports out of git.
- **Requirements:** R11, R14
- **Dependencies:** None
- **Files:** `imessage-wrapped.py`, `tests/message_db.py`, `tests/test_imessage_wrapped.py`, `.gitignore`
- **Approach:**
  1. Move argument parsing into `main()` per KTD2, and pass the year to the code that needs it.
  2. Add a builder that creates temporary Messages and Contacts databases containing only the columns the script reads.
  3. Load the script by file path, because its name contains a hyphen.
  4. Ignore `imessage-wrapped-*.csv`, `imessage-wrapped-*.png` and `imessage-wrapped-*.svg`.
- **Execution note:** Cover the current totals, streaks, hours and card before changing any counting rule.
- **Patterns to follow:** `pop_flag`, `get_streaks` and `build_card_svg`.
- **Test scenarios:**
  - `--csv 2024` uses the year 2024 and the default filename.
  - `2024 --csv a.csv --card b.png` sets the year and both filenames.
  - A ten-day two-way streak across a daylight saving change reports 10 days.
  - Messages at 23:30 local time on December 31 fall in the correct year on both sides of the boundary.
  - Daily one-way messages from a short code produce no streak.
  - A card built from a database with named contacts contains none of those names.
  - When PNG conversion fails, the card is saved as an SVG and the user is told.
- **Verification:** The suite passes on Python 3.9, and importing the script has no side effects.

### U2. Correct people, bubbles and reactions

- **Goal:** Make the existing sections accurate.
- **Requirements:** R1, R2, R3, R4, R13
- **Dependencies:** U1
- **Files:** `imessage-wrapped.py`, `tests/test_imessage_wrapped.py`
- **Approach:**
  1. Add one shared source of one-on-one messages using KTD3, and use it for the yearly, monthly and green bubble contact rankings and for streaks. Message totals, monthly volume and the bubble breakdown keep counting every message.
  2. Total by person key per KTD4 before taking the top ten, because limiting first can drop a split contact.
  3. Replace the substring phone match with KTD5.
  4. Apply KTD6 to every reaction query, including custom reactions.
  5. Treat SMS and RCS as green, and add the bubble results, green contacts, texting style and streak dates to the CSV.
- **Test scenarios:**
  - Covers AE1. Group messages credit no individual member.
  - Covers AE2. Phone and email totals merge into one entry.
  - Covers AE3. A removed reaction is not counted.
  - A contact split across two addresses, each ranked outside the top ten, enters the list when their combined total qualifies.
  - A group with one remaining member is still treated as a group.
  - Short code `72345` does not match a contact whose number contains those digits.
  - iMessage, SMS, RCS, unknown and empty service values add up to the total.
  - Group messages still count in the totals, monthly volume and bubble breakdown.
  - The CSV includes the bubble results, green contacts, texting style and streak dates.
  - With no Contacts access, rankings fall back to phone numbers and emails.
- **Verification:** Contact rankings, streaks and the card all use the corrected rules.

### U3. Year-over-year changes

- **Goal:** Show what changed since the previous year.
- **Requirements:** R5, R13
- **Dependencies:** U2
- **Files:** `imessage-wrapped.py`, `tests/test_imessage_wrapped.py`
- **Approach:** Use the same totals code for both years. When the chosen year is still in progress, compare the same dates in the previous year. When the previous year's first message is after January 31, label its history as partial.
- **Test scenarios:**
  - 150 messages against 100 the year before shows +50%.
  - Covers AE4. No previous-year messages leaves the section out.
  - A zero value the year before shows the change as a count, not a percentage.
  - A year in progress excludes previous-year messages after today's date.
  - A previous year that begins in June is labeled partial.
- **Verification:** Each comparison matches a separate run for the previous year over the same dates.

### U4. Group chat ranking

- **Goal:** Rank the busiest group chats.
- **Requirements:** R6, R12, R13
- **Dependencies:** U2
- **Files:** `imessage-wrapped.py`, `tests/test_imessage_wrapped.py`
- **Approach:** Join split groups by `original_group_id` when the column and value exist. For unnamed groups, show up to three member names followed by a count of the rest.
- **Test scenarios:**
  - A named group shows its name and its message count once, whatever its size.
  - An unnamed group of five other people shows three names and "+2".
  - Two chat rows with the same `original_group_id` merge.
  - A database without the `original_group_id` column still produces a ranking.
  - A year with no group messages leaves the section out.
- **Verification:** A group's count equals the number of distinct messages in its chat rows.

### U5. Reply times and conversation starters

- **Goal:** Show who replies faster and who texts first.
- **Requirements:** R7, R8, R13
- **Dependencies:** U2
- **Files:** `imessage-wrapped.py`, `tests/test_imessage_wrapped.py`
- **Approach:** Process each person's one-on-one messages in time order and apply KTD7. Read eight hours before January 1 for context, without counting those messages. Show medians, because a few slow replies would distort an average. Overall figures include only people with messages in both directions that year, so login codes and alerts do not count as conversation starts. Label the results with the rule: replies within 8 hours, and first message after 8 or more quiet hours.
- **Technical design:** Directional only. For each message: if the gap since the previous one is eight hours or more, its sender gets a start. Otherwise, if the sender changed, the gap is a reply time for that sender.
- **Test scenarios:**
  - Covers AE5. Reply time and both starts match the example.
  - Three messages in a row from them followed by one from you give one reply, timed from their last message.
  - A gap of 7 hours 59 minutes is a reply, and a gap of exactly 8 hours is a new conversation.
  - A conversation that runs past midnight on December 31 does not add a start on January 1.
  - A person who never replied shows no reply time instead of zero.
  - Daily one-way messages from a short code add no starts.
  - The terminal and CSV labels state the eight-hour rule.
  - Messages sent by phone and email to the same person form one timeline.
- **Verification:** Overall starts equal the sum of starts across one-on-one contacts with messages in both directions.

### U6. Most-used emoji

- **Goal:** Rank the emoji in messages you sent.
- **Requirements:** R9, R10, R11, R13
- **Dependencies:** U1
- **Files:** `imessage-wrapped.py`, `tests/test_imessage_wrapped.py`, `tests/check_decoder.py`
- **Approach:**
  1. Decode `attributedBody` per KTD8: after the `NSString` marker, read `0x2B`, the length, then the UTF-8 text. Lengths under 128 use one byte, `0x81` is followed by a two-byte little-endian length, and `0x82` by a four-byte one.
  2. Count joined emoji, flags and keycaps as single emoji, and combine skin tones under the base emoji.
  3. Keep only counts, and discard each message's text once it has been counted.
  4. Add `tests/check_decoder.py`, a read-only check the repo owner can run on a real database. It compares decoded text with `text` wherever both exist and prints only match, mismatch and skipped counts. The generated test bytes cannot prove the layout is right, because they assume the same layout as the decoder.
- **Execution note:** Write the decoder test-first, using generated byte sequences and no real messages.
- **Test scenarios:**
  - `text` is used when present, and `attributedBody` when `text` is empty.
  - Bodies of 127, 128 and 70,000 bytes decode in full.
  - A truncated or unrecognized body is skipped and added to the skipped count.
  - 👩‍👩‍👧, 🇺🇸 and 1️⃣ each count once, and 👍🏽 counts as 👍.
  - Plain digits, © and received messages are not counted.
  - A unique phrase in a message never appears in the terminal output, CSV or card.
- **Verification:** On a real database, `tests/check_decoder.py` reports zero mismatches.

### U7. Documentation

- **Goal:** Explain the new stats and the corrected rules.
- **Requirements:** R1, R10, R11
- **Dependencies:** U2, U3, U4, U5, U6
- **Files:** `README.md`
- **Approach:** List the new sections, state that contact rankings exclude groups, and define a conversation and a reply. Say that emoji counts read message text on the Mac and never save it. Correct the custom reaction and removed reaction codes, and add the test command.
- **Test scenarios:** Test expectation: none -- documentation only.
- **Verification:** Every section in the report is described, and the privacy section matches the script's behavior.

---

## Verification Contract

| Gate | How to check | Applies to |
|---|---|---|
| Tests on macOS Python 3.9 | `/usr/bin/python3 -m unittest discover -s tests` | U1–U6 |
| Tests on current Python | `python3 -m unittest discover -s tests` | U1–U6 |
| No new dependencies | Imports are standard library only | All units |
| PNG card | Run `--card` outside any sandbox and look at the image | U1, U2 |
| Emoji decoder on real data | The repo owner runs `python3 tests/check_decoder.py` and sees zero mismatches | U6 |
| Real database | The repo owner runs the script and checks both Success Criteria | U2–U6 |

Real message data must not be used in tests, fixtures or logs.

---

## Definition of Done

- Every requirement is met, and each acceptance example has a passing test.
- Both test commands pass.
- The repo owner has confirmed the Success Criteria and the decoder check on a real database.
- The README matches the script's behavior.
- The diff contains no abandoned code, personal data or exported files.
