GA Mod Manager v1.0
===================
A mod manager for No Man's Sky on Windows.

Start: use the "GA Mod Manager v1.0" shortcut made by setup.
Without setup: double-click Start_GA_Mod_Manager.bat (needs Python 3 from python.org).
7-Zip is needed for .7z and .rar mods.

What is in 1.0
- My mods: on/off, order, groups, notes, and lines that show which mods clash.
- Clashes, Needs (helper programs and Nexus links), Files.
- Nexus Mods: account, new mods, "Mod Manager Download", small download window, endorse and track.
- Setups you can share, Undo, game update guard, problem report.
- Tells you when a newer version is released on GitHub. Nothing is downloaded unless you press "Update now".

If "Mod Manager Download" does nothing or opens another program
  Account > Test in my browser. In LibreWolf: Settings > General > Applications > search "nxm" > "Always ask",
  then test again and pick the Python program.

Your key is stored encrypted for your Windows user and sent only to Nexus. Do not share this app publicly
without registering it with Nexus. If you delete this folder, turn the download button off first.
Your data is in the "data" folder.

What is new in v15 (folder ModManager_v15)
- The "Not saved yet / Save to game / Cancel changes" panel is now in the left bar, under Settings.
- Right-click a mod (or several picked mods): switch on/off, move to a folder, copy to a folder, open its folder, rename, make a safe copy, delete.
- Delete is safe: mods go to the manager's storage and come back from Undo.
- "Switch all on" button next to "Switch all off" (also in the right-click menu).
- Ctrl+A picks every mod. The Delete key deletes the picked mods (asks first).
- The picked-mods bar has Move, Copy and Delete buttons.
- A new version folder now finds the data of any older ModManager_v folder (before it stopped at v13).
- Small clean-ups of unused code.

What is new in v16 (folder ModManager_v16)
- New "Win" button on a mod row that is overwritten by other mods. One click puts the mod above the strongest mod that overwrites it, so it wins. Also in the right-click menu and the side window.
- Right-click menu and side window: "Put under what it overwrites" (let them win), "Pick the mods that overwrite it", "Pick the mods it overwrites", Move to top, Move to bottom.
- Ctrl+Z undoes the last order change (up to 60 steps). Also in the right-click menu on empty space.
- Dragging a mod now scrolls the list up and down by itself when you hold it near the top or bottom edge. Dropping below the last mod puts it at the end.
- Right-click on a group heading: switch its mods on/off, pick them, fold/open (one or all groups), rename or change colour, new group above, move group to top/bottom, move or copy its mods to a folder, remove the heading, delete its mods.
- Right-click on empty space: switch all on/off, new group, fold/open all, check updates, refresh, save/cancel. Other tabs: refresh. The browser's own menu no longer shows (it still shows inside text boxes).
- Lighter colours, soft blue selected tab, light Save panel, and status signs on every row (✓ good, ! warning, ✕ replaced, – off).
- Clear messages when a search or filter blocks dragging or moving.

What is new in v17 (folder ModManager_v17)
- Fixed: old downloads no longer show up all at once when the manager opens. It now remembers files by name and size, and treats everything already there as old.
- Fixed: mods that are already installed are never shown as new downloads.
- Downloads from Nexus now arrive quietly (no small window). They show in the "New mods" tab and in "Downloads", with Install, Delete and Info next to each one.
- Nothing installs by itself unless you switch on "Install downloads by myself" in Settings.
- A message tells you when a download is ready.
- Account tab: a button that stops Edge, Chrome, Brave, Vivaldi and Chromium asking 'Open Python?' for nexusmods.com (this Windows user only, can be turned off).
- The 'Downloading now and recent' list is gone from the Downloads tab.
- Much faster start: the manager no longer waits about 17 seconds to look for old copies of itself.
- My mods: one sticky bar that stays when you scroll. Search, Show, + Group, Auto-arrange, Check updates and a ⋯ menu (switch all on/off, sort, fold groups, export). Picked-mods buttons are in the same bar. Right-click has the same options, plus put in a group.
- Settings: one game card, four download/update switches, About with the Desktop shortcut, and 'Something wrong / another game copy' folded away. The small download window options are gone from Settings.
- Dragging a mod: the clash lines now follow it and slide with the mouse instead of staying behind.
- My mods rows: every column (number, switch, name, type, status, Win and arrows) is now in the same place on every row. The version is shown only when the name does not already have it. The update badge sits after the name.
- The Play, Refresh, Help, account, update and download buttons moved from the top bar to the left bar.
- The orange update button opens a new Updates page: one card per mod with its picture, old and new version, and a Download button. 'Download all updates' for Premium accounts.
- New Guide tab: a setup checklist that ticks itself (game, mod list, 7-Zip, Nexus account, download button, first mod), 11 step-by-step sections, a fix-it section and the keyboard shortcuts. The Help button and the first start both open it.
- Deep check for other users (v17): "Needs" page is now "Requirements", "Undo" page is now "Backups" (Ctrl+Z undo is separate).
- Play now starts GOG and Xbox copies too (before it always asked Steam).
- Clear names: "Install downloads automatically", filter "Only with warnings", "Make a copy" everywhere.
- Mod info from Downloads or Updates opens beside that page; the old New mods / Popular lists can no longer pop up.
- Removed leftovers of the small download window, fixed messages that pointed to places that moved.
- Desktop shortcut is named "GA Mod Manager" (no version, so updates do not make a second one).
- Start_GA_Mod_Manager.bat finds Python on any PC (no fixed Python 3.14 path first).
- After "⇡ Win", "⇣ Put under", To top / To bottom and "Place" the list scrolls to the mod and flashes its row, so it never disappears off screen.
