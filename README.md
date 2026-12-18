# GA Mod Manager

A Windows mod manager for No Man’s Sky. See what’s enabled, find out why a mod is being overridden, and save the load order you want to play with.

[Download the Windows installer](../../releases/latest)

![My mods with the Integrated Planets artwork and author details from Nexus Mods](screenshot-my-mods.png)

## See which mod wins

Drag mods into order, switch them on or off, and group them so a long list is easier to work with. Select a mod to see lines to the other mods it clashes with. **Clashes** shows which one wins and whether it overrides a whole file or specific settings. You can move a different mod above it or mark the clash as reviewed if the result is what you wanted. Use **Files** to look up a game file and see which mods contribute to it.

![The Clashes tab shows which mod wins and lets you change the order](screenshot-clashes.png)

## Manage helpers in the same place

If a mod needs GhaziAO Core, Nozavolochen, or another recognized helper, the manager tells you on the mod’s row. **Requirements** shows what’s missing, and **Helper programs** lets you switch installed helpers on or off or remove them. The manager asks before installing a mod that ships with its own program files, such as Realistic Star Systems. If two helpers need the same filename, you can keep both installed and choose which one runs.

![Helper programs and the mods that need them](screenshot-helpers.png)

## Install from an archive or from Nexus Mods

Drop a ZIP, RAR, or 7z archive onto the manager. You can also drag files out of WinRAR. If a mod comes with several parts, the manager lets you pick the ones you want. If a RAR or 7z archive won’t open, install 7-Zip and try again.

Connect your Nexus Mods account to browse mods and use **Mod Manager Download** from Nexus. With Premium, you can also start downloads from inside the app. The **Downloads** tab shows what’s downloading and what’s ready to install.

![The Downloads tab with a drag-and-drop area and downloaded archives](screenshot-downloads.png)

## Check for mod and game updates

Link a mod to its Nexus page and the manager can tell you when a newer version is available. The **Updates** page puts those mods in one list so you can choose what to update.

When No Man’s Sky updates, the manager shows a notice. You can switch off your mods to see if the game runs on its own, then restore the ones that were on.

![Mod updates showing the Better Deposit Colors thumbnail and available version](screenshot-updates.png)

## Save, share, and restore a load order

Use **Setups** to keep different load orders and enabled mods for things like regular play or screenshots. Share a setup as a small JSON file. A friend can open it, see which mods are missing or on a different version, and apply the order for the mods they already have. The file contains mod names, versions, Nexus IDs, load order, and which mods are enabled. Mod files, personal notes, and account details stay out of the setup file.

**Backups** keeps earlier load orders automatically when you save. You can also bring back removed mods and restore copies you made in the manager.

## Make a problem report

If a mod stops working and you need a hand, go to **Settings → Something wrong, or another copy of the game** and click **Make report**. The manager creates a ZIP with your game build, load order, clashes, helper status, and any relevant logs it finds. You decide who gets the ZIP. Your Nexus key stays out of it.

## Getting started

Run the [Windows installer](../../releases/latest) and open **Guide**. It checks that the manager found the right game folder and walks you through your first install. You don’t need admin rights. Windows may show a warning because the installer is unsigned.

Close No Man’s Sky before pressing **Save to game** to apply your load order and on/off changes. Installing or removing mod files and using the helper controls takes effect when the action finishes.

![The Guide walks through setup and checks the game folder](screenshot-guide.png)

