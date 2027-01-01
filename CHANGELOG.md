# Changes

Every update gets its own version number and its own pull request. Newest first.

## v1.0.4
- Enable automatic mod updates in Settings. Premium downloads run in the background. Free users authorize each download with Mod Manager Download on Nexus.
- Checks run on activation, every six hours while open, and on demand. Updates wait for the game to close.
- Single, matching main files with newer numeric versions are backed up before replacement. Ambiguous variants and native plugins stay manual. Restoring a backup pauses automatic updates for that mod.

## v1.0.3
- **"Mod manager download" no longer opens a second manager and a black cmd window.** The link helper (`nxm.py`) now looks for an open manager in every place one can be (its own data folder, the installed copy's, the last plain-folder copy's) and gives the link to it. Before, a copy that found none in its own folder started a new manager through the .bat file.
- A manager started by the link now starts hidden (no console window).

## v1.0.2
- **Downloads tab waits for unfinished files.** A file your browser is still saving shows "Still downloading…" and its Install button is off. It turns on by itself when the file is complete. A cut-off file shows "Damaged".
- **A file is opened by what it really is, not by its name.** A `.rar` or `.7z` that was renamed to `.zip` now installs.
- **Clear messages.** A broken or unfinished download says so and tells you to wait or download it again (before: "Could not open the zip: File is not a zip file").
- **Errors are written to `data/errors.log`** (kept short), so a problem can be traced later.
- Realistic Star Systems' own `xinput9_1_0.dll` is found by itself and listed under Helper programs (this was already in v1.0.1).

## v1.0.1
- Clearer mod rows: the status sits under the mod name; clash pages say how many files or settings are overridden.
- Notes that load order and on/off changes apply on "Save to game", while installs and helper actions apply at once.
- README rewritten in plain language, with new screenshots.

## v1.0
- First release.
