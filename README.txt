GA Mod Manager v1.0.4
===================
A mod manager for No Man's Sky on Windows.

Start: use the "GA Mod Manager" shortcut made by setup.
Without setup: double-click Start_GA_Mod_Manager.bat (needs Python 3 from python.org).
7-Zip or WinRAR is needed for .7z and .rar mods.

Settings > Automatically update installed mods enables protected upgrades. Restore earlier versions from Backups.

What is new in 1.0.3
- The "Mod Manager Download" button on Nexus no longer opens a second manager or a black cmd window. The link goes to the manager that is already open.

What is new in 1.0.2
- The Downloads list waits for files that are still downloading, and opens a file by what it really is (a .rar named .zip now installs).
- Clear messages for broken downloads; errors are also saved in data\errors.log.

Features
- My mods: on/off, order, groups, notes, and lines that show which mods clash.
- Clashes, Requirements (helper programs and Nexus links), Files, Setups, Backups, Settings and a Guide that checks your setup.
- Helper programs: the manager knows which mods need GhaziAO Core or Nozavolochen, says so on the mod's row (orange switch), and shows them under My mods and Requirements. You can switch a helper on or off or delete it, like a mod.
- Mods that bring their own program file (for example Realistic Star Systems) install with a question first. Two helpers that use the same file name can both be installed; only one runs, and switching one on switches the other off.
- Install .zip, .rar and .7z files by dragging them onto the manager, also out of WinRAR.
- Nexus Mods: account, new mods, "Mod Manager Download", endorse and track, update checks.
- Setups you can share, Backups, game update guard, problem report.
- Tells you when a newer version is released on GitHub. Nothing is downloaded unless you press "Update now".

Load order and mod on/off changes take effect when you press "Save to game".
Mod installs, file removals, and helper actions update game files as soon as they complete.

If "Mod Manager Download" does nothing or opens another program
  Account > Test in my browser. In LibreWolf: Settings > General > Applications > search "nxm" > "Always ask",
  then test again and pick GA Mod Manager.

Your key is stored encrypted for your Windows user and sent only to Nexus. Do not share this app publicly
without registering it with Nexus. Your data is in the "data" folder (or %LOCALAPPDATA%\GA Mod Manager when installed).
