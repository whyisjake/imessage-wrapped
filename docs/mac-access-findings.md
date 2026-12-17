# Mac app access findings

Results from small signed test apps that start a bundled Python 3.14.11. They're for the Mac app plan in `docs/plans/2026-12-16-1842-feat-mac-app-plan.md`.

## macOS 27.3 (26C62), Apple Development signature

In every row, the app and its bundled Python could read the same folders.

| Access given | Messages | Contacts |
|---|---|---|
| None | Denied | Denied |
| Full Disk Access | OK | OK |
| Messages folder chosen in a file picker | OK | Denied |
| The same, plus the standard Contacts prompt | OK | Denied |
| Messages and Contacts folders chosen in a file picker | OK | OK |
| The same, after quitting and reopening the app | OK | OK |

- **The app can ask for access itself.** Choosing each folder in an `NSOpenPanel` is enough. It needs no Full Disk Access, and works without reopening the app.
- **The standard Contacts prompt doesn't help.** It doesn't open the folder that the script reads.
- **Python gets the app's access.** It needs no permission of its own.
- **Denied and missing can be told apart.** Without access, looking up a file works, but reading it or listing its folder fails with `EPERM`. A file that doesn't exist gives `ENOENT`.
- **Running the app doesn't break its signature** when Python starts with `-I -B`.

The last two rows come from a new app that never asked for Contacts. Full Disk Access was turned on for an earlier test app, not this one.

## Still to test

- Whether folder access survives a restart and an app update
- A notarized copy, downloaded with a browser and opened on a new user account
- macOS 14, including whether the file picker works the same way
