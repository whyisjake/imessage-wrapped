---
title: Mac App - Plan
type: feat
date: 2026-12-16
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Mac App - Plan

## Goal Capsule

- **Objective:** Someone who has never used Terminal can download iMessage Wrapped, open it, see their year in messages, and share their card.
- **Means:** A small SwiftUI app that runs the existing script with a bundled Python and shows its report page (KTD1, KTD2).
- **Authority:** Requirements win on behavior, KTDs win on mechanism, and units add only local detail.
- **Execution profile:** U1 is a go or no-go test. Do not start U3 or later until it passes. Build U5 before U4.
- **Stop conditions:** Stop if the app would have to write to `chat.db`, send data off the Mac, or keep a second copy of the counting rules.
- **Finishing:** The implementer builds and tests the app. The repo owner supplies the signing identity, tries the app on their own Mac, and decides when to publish a release.

---

## Product Contract

### Summary

The app has a year picker, the full report page, an optional streak name, and buttons to save or share the card.
First launch walks people through giving the app access to their messages.
It ships as a signed and notarized download on GitHub Releases, and the script keeps working as it does today.

### Problem Frame

The script needs Terminal, Python 3 and Full Disk Access for Terminal.
Macs don't come with a working Python 3 until Apple's developer tools are installed.
Giving Terminal Full Disk Access also gives that access to everything run from it.
That leaves out most people who would enjoy the card.

### Key Decisions

- **The app runs the script rather than reimplementing it.** Two sets of counting rules would drift apart. Governs R5, R6.
- **The report page from `--html` is the app's main view.** Native charts would have to be built and maintained separately. Governs R2.
- **The app is distributed outside the Mac App Store.** App Store apps must be sandboxed, which conflicts with reading the Messages database. Governs R11.

### Requirements

**Report and card**

- R1. The app lists the years that have messages and opens on the most recent complete one, or the current year if there is no other.
- R2. Choosing a year shows the same report page that `--html` creates.
- R3. A person can enter or clear a streak name, and the card updates to match.
- R4. A person can save the card as a PNG or share it from the standard Mac share menu.
- R5. For the same database, year and streak name, the app's report and card match the script's, apart from the time the report was made.
- R6. The command-line script keeps its current commands and output.

**Access and privacy**

- R7. Without access to messages, the app shows how to grant it and which two folders it needs.
- R8. With access to messages but not contacts, the app still shows the report and explains why it has phone numbers instead of names.
- R9. The app makes no network requests.
- R10. Report files are readable only by the current user, and the app deletes them when it quits. After a crash, it deletes leftovers the next time it opens.

**Distribution**

- R11. The download opens on a Mac that has never seen it, with no Gatekeeper warning beyond the normal first-open question.
- R12. The app runs on Apple silicon Macs with macOS 14 or later, with no need to install Python or developer tools.

### Key Flows

- F1. First launch
  - **Trigger:** The app opens and can't read the Messages folder.
  - **Steps:** The app explains why it needs access, opens Privacy & Security, names the two folders, and checks again when the person returns or clicks **Check Again**.
  - **Outcome:** The report appears, or the app asks the person to quit and reopen it.
  - **Covers:** R7, R8
- F2. Share a card
  - **Trigger:** The person picks a year and optionally types a streak name.
  - **Steps:** The app makes the report and card, then offers **Save Card** and **Share**.
  - **Outcome:** Only the card leaves the app. The full report has no share button because it contains contact names.
  - **Covers:** R3, R4

### Acceptance Examples

- AE1. **Covers R8.** Given access to only the Messages folder, when the report opens, then totals are correct, people appear as phone numbers, and a notice explains how to add Contacts.
- AE2. **Covers R3.** Given a year with no streak, when a streak name is entered, then the card shows total messages and the app says the name wasn't used.
- AE3. **Covers R7.** Given a Mac where Messages has never been used, when the app opens, then it says there are no messages here instead of asking for access.

### Scope Boundaries

- Charts drawn with native Mac controls are out. The report page is the chart view.
- The app never offers to share or publish the full report.

#### Deferred to Follow-Up Work

- Intel Macs
- Automatic updates and an update check
- A Homebrew cask
- CSV export from the app

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Bundle a pinned CPython 3.14 from `python-build-standalone` and run the script as a child process.** The script is already tested on 3.14 and takes about 2 seconds on a real database, so there is no speed reason to rewrite it. The stripped Apple silicon build in release `20261215` is a 23 MB download. Pin its version and checksum in the repo. Start it with `-I -B`, so it ignores the person's own Python settings and never writes cache files into the signed app.
- KTD2. **Show the page in a `WKWebView` with a non-persistent data store.** Load the local file, allow only that file, and refuse any other navigation. The page's own security policy already blocks network requests.
- KTD3. **Add one machine-readable option, `--check`, to the script.** It prints JSON with the state of the Messages and Contacts folders and the years that have messages. With a year, it also says whether that year has a streak. The app uses existing options for everything else, so it never parses the terminal report.
- KTD4. **Detect access by trying to read, never by asking macOS.** There is no public API for checking Full Disk Access. The bundled Python does the check, because it is the process that needs the access.
- KTD5. **Ask for each folder with a file picker, and keep Full Disk Access as the fallback.** U1 showed on macOS 27.3 that choosing `~/Library/Messages` and `~/Library/Application Support/AddressBook` in an `NSOpenPanel` lets the app and its bundled Python read both, lasts after the app is reopened, and needs no System Settings. The standard Contacts prompt doesn't open that folder, so the app doesn't use it. Full Disk Access instructions stay as a fallback, written without the `Privacy_AllFiles` link, which no longer works on 27.3.
- KTD6. **Sign every Mach-O file in the bundle individually, from the inside out, with the hardened runtime.** Do not use `codesign --deep`. Add an entitlement only if U1 shows that one is needed.
- KTD7. **Build releases with a local script, not CI.** The signing key stays on the owner's Mac, and the project has no CI today.

### High-Level Technical Design

```mermaid
flowchart TB
  A[App opens] --> B[Bundled Python runs the script with --check]
  B -->|Messages denied or unreadable| C[Setup screen]
  C -->|Check Again or app reactivates| B
  B -->|Messages missing, or no years| D[Empty screen]
  B -->|Messages OK, with years| E[Year picker]
  E --> F[Run the script with --html, --card and --streak-name]
  F --> G[Private temporary folder]
  G --> H[Report page in the window]
  G --> I[Save or share the card PNG]
  B -->|Contacts denied| J[Notice above the report]
  J --> H
```

### Alternatives Considered

| Approach | Why not |
|---|---|
| Rewrite the stats in Swift | It duplicates the SQL, the message decoder and the emoji rules, and every later fix would be needed twice. |
| Load Python inside the app process | It avoids relying on how macOS passes access to child processes, but adds C bridging code. This is the fallback if U1 fails. |
| Package the script with PyInstaller | It adds a build dependency and still gives no native setup screen. |
| Use the Python that Apple's developer tools install | Most people don't have it, which breaks R12. |

### Assumptions

- Access granted to the app also covers the Python process it starts. Apple staff describe this as how macOS usually works, but also call the rules undocumented. One developer reported a Python helper that didn't inherit other permissions. U1 tests it.
- Python files can live under `Contents/Resources` and pass notarization when each Mach-O file is signed. Apple warns that nonstandard locations can cause signing problems. U1 tests this too.
- The owner's Apple Developer membership can create a **Developer ID Application** certificate. This is not the certificate used for App Store releases.

### Risks

| Risk | Response |
|---|---|
| macOS doesn't pass access to the child process | U1 finds out first. Fall back to loading Python in the app process. |
| Folder choices on 27.3 behave differently than reported, since parts come from commentary and not Apple | U1 records what really happens, and U4 writes the instructions from that record. |
| Apple changes the Messages database | The script already has to handle this. A script fix ships in the next app build. |
| The app's name uses Apple's "iMessage" trademark | See Open Questions. |

### Open Questions

- **Deferred, needed before U6:** What should the app be called? A public app named "iMessage Wrapped" uses Apple's trademark and Spotify's campaign name. Keep the name in one build setting so it is easy to change.

### Sources

- [Apple: If an app asks for Full Disk Access](https://support.apple.com/149699) and [Apple's developer news post on the 27.3 changes](https://developer.apple.com/news/?id=oqng0zjk)
- [Apple forum: the Full Disk Access link on 27.3](https://developer.apple.com/forums/thread/858112)
- [Apple forum: Swift parent and Python child](https://developer.apple.com/forums/thread/805245) and [Apple forum: responsible code](https://developer.apple.com/forums/thread/760291)
- [Michael Tsai on Full Disk Access in 27.3](https://mjtsai.com/blog/2026/11/17/full-disk-access-in-macos-27-3/)
- [python-build-standalone distributions](https://gregoryszorc.com/docs/python-build-standalone/main/distributions.html)
- One [third-party post](https://dev.to/itsproali/macos-273-the-permission-change-you-wont-see-on-your-own-mac-6bf) says apps can ask for a single private folder such as Messages. Apple's 27.3 release notes don't mention it, but U1's tests showed that a file picker grants access to each folder. See `docs/mac-access-findings.md`.

---

## Output Structure

```text
mac/
  iMessageWrapped.xcodeproj
  App/
    iMessageWrappedApp.swift
    ScriptRunner.swift
    AccessCheck.swift
    SetupView.swift
    ReportView.swift
  Tests/
    ScriptRunnerTests.swift
    AccessCheckTests.swift
  scripts/
    fetch-python.sh
    release.sh
  python.lock
```

---

## Implementation Units

### U1. Prove access and notarization

- **Goal:** Show that a signed, notarized app can read both folders through its bundled Python before anything else is built.
- **Requirements:** R7, R8, R11, R12; KTD1, KTD4, KTD6
- **Dependencies:** A Developer ID Application certificate
- **Files:** `mac/iMessageWrapped.xcodeproj`, `mac/App/iMessageWrappedApp.swift`, `mac/scripts/fetch-python.sh`, `mac/python.lock`, `docs/mac-access-findings.md`
- **Approach:**
  1. Build a one-window app that runs the bundled Python and reports whether it can read each folder.
  2. Sign, notarize and staple it, then download it through a browser so Gatekeeper checks it.
  3. Test it from a new user account on macOS 27.3, with full access, with each folder alone, and with no access.
  4. Repeat the full-access and no-access cases on macOS 14, in a virtual machine if needed.
  5. Verify the signature again after the app has run, to show that Python didn't change the bundle.
  6. Record the results, including the exact error for each denied folder, whether a denied folder can be told apart from one that doesn't exist, and whether the app has to be reopened after access is granted.
- **Execution note:** This is a runtime proof. Delete the test window once the findings are recorded.
- **Test expectation:** none -- the result is the recorded findings from real Macs.
- **Verification:** The findings file answers every assumption above. If the child process can't get access, revise KTD1 before continuing. If denied and missing look the same, ask the owner to reword AE3.
- **Status (2026-12-17):** Access is proven on macOS 27.3 with an Apple Development signature: the bundled Python gets the app's access, denied and missing can be told apart, no reopen is needed, and the signature survives a run. Notarization, the new-account test and macOS 14 are still to do, and wait for a Developer ID Application certificate. Results are in `docs/mac-access-findings.md`.

### U2. Add `--check` to the script

- **Goal:** Give the app a stable way to learn about access and years.
- **Requirements:** R1, R6, R7, R8; KTD3
- **Dependencies:** None
- **Files:** `imessage-wrapped.py`, `tests/test_imessage_wrapped.py`, `README.md`
- **Approach:** Report Messages and Contacts each as `ok`, `denied`, `missing` or `unreadable` (a file that's there but isn't a database). Contacts is `ok` when any source can be read, unless one is denied. Don't use `exists()`, because Python 3.14 returns false when access is denied. Look up the path directly: not found means `missing`, and a permission error means `denied`. Then run a real query, because SQLite can open a file it isn't allowed to read. List years from the same filtered messages the report counts. Print no names, numbers or message text.
- **Patterns to follow:** `pop_flag`, `hide_self_chats`, `get_direct_messages` and `get_streaks` in `imessage-wrapped.py`. Don't copy the access checks in `get_db` and `load_contacts`.
- **Test scenarios:**
  - A database with 2024 and 2025 messages returns both years, and `ok` for both folders.
  - A missing `chat.db` returns `missing` with no years and valid JSON.
  - An unreadable `chat.db` returns `denied`, not `missing`.
  - An unreadable Messages folder returns `denied`, not `missing`, on both Python versions.
  - An unreadable Contacts folder returns `denied` for Contacts and `ok` for Messages.
  - A database with no messages returns `ok` and an empty list of years.
  - A year with a streak and a year without one are reported correctly.
  - A year whose only messages are in a chat with yourself isn't listed.
  - The output contains no contact name, phone number or message text from the test database.
- **Verification:** The new tests and all existing tests pass on Python 3.9 and 3.14.

### U3. Run the script from the app

- **Goal:** Turn a year and streak name into a report page and a card.
- **Requirements:** R2, R3, R5, R9, R10; KTD1, KTD3
- **Dependencies:** U1, U2
- **Files:** `mac/App/ScriptRunner.swift`, `mac/App/AccessCheck.swift`, `mac/Tests/ScriptRunnerTests.swift`, `mac/Tests/AccessCheckTests.swift`
- **Approach:** Copy `imessage-wrapped.py` into the app at build time from the repo root, so there is only one copy in git. Pass arguments as a list, never through a shell. Discard the terminal report, because it contains names, and never log it. Follow these rules for each run:
  1. Create a new folder with mode `0700`, and set the script's `TMPDIR` to it. The card is readable by other users on its own, and the script's card step leaves a temporary file behind if it is stopped.
  2. Count a run as successful only if the script exits with 0 and both the page and the PNG exist. The script exits with 0 even when it falls back to an SVG card or finds no messages.
  3. After a failure, use `--check` to choose the message. Never show the script's own output.
- **Test scenarios:**
  - A synthetic database produces the same page and card as running the script directly, ignoring the time stamp.
  - A streak name with quotes, inner spaces or emoji appears on the card as typed.
  - A streak name that starts with `--` or contains a control character is rejected with a clear message before the script runs.
  - A run that produces an SVG instead of a PNG is treated as a failure, and **Save Card** stays unavailable.
  - Covers AE2. A year with no streak reports that the name wasn't used.
  - Choosing a second year while the first is loading shows only the second.
  - A script failure shows an error the person can act on, with no names in it.
  - Quitting deletes every run folder, including one from a run that was stopped partway.
  - Folders left by a crash are deleted at the next launch.
  - Tests set the script's `HOME` to a folder with synthetic databases, and fail if it isn't set.
- **Verification:** Tests pass with synthetic data only, and the built app contains a script identical to the one in the repo root.

### U4. Build the setup screen

- **Goal:** Get a person without Terminal experience from first launch to a report.
- **Requirements:** R7, R8; F1; KTD4, KTD5
- **Dependencies:** U1, U3, U5
- **Files:** `mac/App/SetupView.swift`, `mac/App/ReportView.swift`, `mac/App/AccessCheck.swift`, `mac/Tests/AccessCheckTests.swift`
- **Approach:** Show one button for each folder, `~/Library/Messages` and `~/Library/Application Support/AddressBook`, each opening an `NSOpenPanel` already in that folder, with a short note on why the app needs it. If the person chooses a different folder, say so and ask again. Offer Full Disk Access steps as a fallback, using what U1 records for macOS 14. Check again when the app becomes active.
- **Test scenarios:**
  - `denied` for Messages shows the setup screen.
  - Covers AE3. `missing` for Messages, or `ok` with no years, shows the empty screen with no request for access.
  - Covers AE1. `denied` for Contacts shows the report with the notice.
  - `missing` for Contacts shows the report with no request for access.
  - Choosing both folders leads to the report without reopening the app.
  - Choosing the wrong folder keeps the setup screen and says which folder is needed.
- **Verification:** Someone who hasn't seen the app gets to a report on a new user account using only the on-screen steps.

### U5. Build the report window

- **Goal:** Let people browse years and share the card.
- **Requirements:** R1, R2, R3, R4; F2; KTD2
- **Dependencies:** U3
- **Files:** `mac/App/ReportView.swift`, `mac/App/iMessageWrappedApp.swift`, `mac/Tests/ScriptRunnerTests.swift`
- **Approach:** Put the year picker, streak name, **Save Card** and **Share** in the toolbar, above the web view. Update the card when the person presses Return in the streak name field, not on every key.
- **Test scenarios:**
  - With 2024, 2025 and part of 2026 available during 2026, the app opens on 2025.
  - With only the current year available, the app opens on it.
  - A saved card is a PNG that matches the card on the page.
  - A link or redirect to any address other than the report file is refused.
  - The window works with the keyboard and VoiceOver, and in light and dark mode.
- **Verification:** The whole of F2 works in the built app with synthetic data.

### U6. Package and document the release

- **Goal:** Produce a download that opens normally, and tell people about it.
- **Requirements:** R6, R9, R11, R12; KTD6, KTD7
- **Dependencies:** U4, U5; the app name
- **Files:** `mac/scripts/release.sh`, `README.md`, `.gitignore`
- **Approach:**
  1. Remove parts of Python the script doesn't need, such as `pip` and Tk, and keep the license texts.
  2. Sign, notarize, staple and package the app. Read credentials from a keychain profile, never from the repo.
  3. Print the version, checksum and size of the finished file.
  4. Add download, setup and removal steps to the README, using made-up data in screenshots.
- **Execution note:** Use install checks on a clean account as proof.
- **Test scenarios:**
  - The script stops if the Python download doesn't match its pinned checksum.
  - The script stops if any Mach-O file is unsigned or the app isn't accepted by Apple.
  - The signature is still valid after the app has made a report.
  - The finished app makes no network connection while it opens, makes a report and shares a card.
- **Verification:** A browser download opens on a clean account and reaches a report. Publishing the release waits for the owner's approval.

---

## Verification Contract

| Gate | How | Units |
|---|---|---|
| Script tests | `python3 -m unittest discover -s tests`, on `/usr/bin/python3` and Python 3.14 | U2 |
| Bundled Python tests | The same suite, run with the app's own Python | U3, U6 |
| App tests | `xcodebuild test` for the app's scheme, with synthetic databases from `tests/message_db.py` | U3, U4, U5 |
| Same numbers | Compare the app's page and card with the script's for three synthetic years, then have the owner repeat it on real data without saving the output | U3 |
| Signing | `codesign --verify --strict`, `spctl` and `stapler validate` all accept the finished app | U1, U6 |
| Clean Mac | A new user account on macOS 27.3 and on macOS 14, starting from a browser download | U1, U4, U6 |

Real messages, names and numbers must never appear in tests, logs, screenshots or the findings file.

---

## Definition of Done

- Every requirement has a passing test or a recorded check on a real Mac.
- A person with no Terminal experience has gone from download to saved card using only the on-screen steps.
- The script's tests pass and its existing commands give the same output as before.
- The repo contains one copy of the counting rules, no signing credentials, and no leftover test app from U1.
- The README covers download, access, privacy and removal.
- The owner has chosen the name and approved publishing.
