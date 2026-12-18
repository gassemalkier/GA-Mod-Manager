<p align="center"><img src="logo.png" alt="GA Mod Manager" width="420"></p>

<p align="center"><b>A light, easy mod manager for No Man's Sky on Windows.</b><br>
Version 1.0 · Python included in the setup · Made with the help of <a href="https://claude.ai">Claude AI</a> by Anthropic</p>

![The My mods page: mods in groups, coloured lines joining the mods that clash, and the details of the picked mod on the right](screenshot-my-mods.png)

<sub>Screenshots use sample mods and a sample account.</sub>

## Get it

1. Open **Releases** and download `GA_Mod_Manager_v1.0_Setup.exe`.
2. Double-click it and follow the steps. No administrator rights are needed.
3. Start **GA Mod Manager** from your Desktop or Start menu.

The setup file is not code-signed, so Windows may show a warning before it runs.

## What you can do

| Page | What it is for |
| --- | --- |
| **My mods** | Switch mods on and off, drag them into order, group, search and filter them. Right-click anything for more options |
| **Downloads** | Mods you download from Nexus arrive here quietly, with **Install** and **Delete** next to them. You can also drop in a `.zip`, `.7z` or `.rar` file |
| **Clashes** | See which mods change the same thing and pick the one you want |
| **Requirements** | See helper programs your mods need, and mods not linked to Nexus |
| **Files** | See every game file your mods touch, and which mod the game takes it from |
| **Setups** | Save your mod setups, or share one small file with a friend |
| **Backups** | Go back to an earlier order, or bring back a removed mod |
| **Settings** | Game info, download and update options, Desktop shortcut, problem report, choosing your game folder |
| **Guide** | A setup checklist that ticks itself, step-by-step help and keyboard shortcuts |

The left bar also has the orange **updates** button (a clean page with only the mods that have a new version), your Nexus account, **Refresh**, **Help** and **▶ Play**.

## A quick look

| | |
| --- | --- |
| ![Clashes page](screenshot-clashes.png) **Clashes.** Pick the mod you want, or say you are happy. | ![Updates page](screenshot-updates.png) **Updates.** Only the mods that have a new version. |
| ![Downloads page](screenshot-downloads.png) **Downloads.** Mods from Nexus arrive quietly, with Install and Delete next to them. | ![Guide page](screenshot-guide.png) **Guide.** A setup checklist that ticks itself, plus step-by-step help. |

## Click a mod, see everything

The panel on the right shows its picture, short description, maker, version and size. Its tabs show clashes, files and your own notes. In the list, coloured lines join the mods that clash: higher on the list wins.

Nothing changes in the game until you press **Save to game**. **▶ Play** starts the game (Steam, GOG or Xbox).

## Nexus Mods

Connect your Nexus Mods account in the manager to:

- see pictures and details for mods linked to Nexus
- press **Mod Manager Download** on the website and install from the Downloads page, with no browser download window (a one-time setting in Account)
- check your mods for updates
- **Endorse**, **Track** and **Vote**

## When the game updates

The manager notices and offers to switch all your mods off with one button, and back on later. If something goes wrong, **Make report** builds one zip you can send to whoever is helping you. Your Nexus key is never included.

## New versions

The manager tells you when a newer release is out. Nothing is downloaded unless you press **Update now**.

## Good to know

- Install [7-Zip](https://www.7-zip.org/) to add `.7z` or `.rar` mods.
- The game is found automatically (Steam, GOG, Xbox). If not, choose its folder in the manager.
- Your Nexus key is stored encrypted for your Windows user and is sent only to Nexus.
- The installed version keeps your data in `%LOCALAPPDATA%\GA Mod Manager`.
- The manager compares files. It cannot see how a mod looks or behaves in the game.

## Run from the source files

Install [Python 3](https://www.python.org/downloads/), put the files in one folder and double-click `Start_GA_Mod_Manager.bat`. Run this way, your data is kept in the `data` folder next to the files. The setup file is built with NSIS from `setup/launcher.nsi` and `setup/setup.nsi`.

## How it was made

This software was made by gassemalkier with the help of [Claude AI](https://claude.ai) by Anthropic, which wrote the code from his ideas and testing.

It is a fan-made tool, not made or endorsed by Anthropic, Hello Games or Nexus Mods.
