# Mac app access findings

Results from a small signed test app that starts a bundled Python 3.14.11. It's for the Mac app plan in `docs/plans/2026-12-16-1842-feat-mac-app-plan.md`.

## macOS 27.3 (26C62), Apple Development signature

| Access | App reads both folders | Bundled Python reads both folders | `--check` |
|---|---|---|---|
| None | No | No | `denied` for both |
| Full Disk Access | Yes | Yes | `ok` for both, with years |

- **Python gets the app's access.** It needs no permission of its own.
- **Denied and missing can be told apart.** Without access, looking up a file works, but reading it or listing its folder fails with `EPERM`. A file that doesn't exist gives `ENOENT`.
- **Running the app doesn't break its signature** when Python starts with `-I -B`.

## Still to test

- Whether the app must be reopened after access is granted
- Whether choosing the Messages folder in a file picker, and allowing Contacts, is enough without Full Disk Access
- Access to each folder alone
- A notarized copy, downloaded with a browser and opened on a new user account
- macOS 14
