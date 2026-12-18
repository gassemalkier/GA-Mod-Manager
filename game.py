"""Finds No Man's Sky on this PC and reads facts about it. Standard library only."""
import os
import re
import string
import struct
import time
from pathlib import Path

NAME = "No Man's Sky"
APPID = '275850'


def valid(path):
    return bool(path) and (Path(path) / 'GAMEDATA').is_dir() and (Path(path) / 'Binaries').is_dir()


def normalise(text):
    """Accepts the game folder, a folder inside it, NMS.exe, or the folder around it."""
    text = str(text or '').strip().strip('"')
    if not text:
        return None
    p = Path(text)
    tries = [p] + list(p.parents)[:3]
    tries += [p / NAME, p / NAME / 'Content', p / 'Content', p / 'steamapps' / 'common' / NAME,
              p / 'common' / NAME]
    for t in tries:
        try:
            if valid(t):
                return t
        except OSError:
            pass
    return None


def _registry(root, path, name):
    try:
        import winreg
        with winreg.OpenKey(getattr(winreg, root), path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except (ImportError, OSError, AttributeError):
        return None


def _gog():
    try:
        import winreg
        base = r'SOFTWARE\WOW6432Node\GOG.com\Games'
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                sub = base + '\\' + winreg.EnumKey(k, i)
                if "man's sky" in str(_registry('HKEY_LOCAL_MACHINE', sub, 'gameName') or '').lower():
                    yield _registry('HKEY_LOCAL_MACHINE', sub, 'path')
    except (ImportError, OSError, AttributeError):
        return


def steam_libraries(roots):
    out = []
    for r in roots:
        if not r:
            continue
        out.append(Path(r))
        try:
            text = (Path(r) / 'steamapps' / 'libraryfolders.vdf').read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        out += [Path(m.replace('\\\\', '\\')) for m in re.findall(r'"path"\s+"([^"]+)"', text)]
    return out


def find(extra_steam=()):
    """Every copy of the game that can be found: [(store, path)]."""
    drives = [d + ':\\' for d in string.ascii_uppercase[2:]] if os.name == 'nt' else []
    drives = [d for d in drives if os.path.isdir(d)]
    steam = [_registry('HKEY_CURRENT_USER', r'Software\Valve\Steam', 'SteamPath'),
             _registry('HKEY_LOCAL_MACHINE', r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath')]
    for d in drives:
        steam += [d + 'SteamLibrary', d + 'Steam', d + r'Program Files (x86)\Steam', d + r'Games\Steam']
    found = [('Steam', lib / 'steamapps' / 'common' / NAME) for lib in steam_libraries(steam + list(extra_steam))]
    found += [('GOG', Path(p)) for p in _gog() if p]
    for d in drives:
        found += [('Xbox / Game Pass', Path(d) / 'XboxGames' / NAME / 'Content'),
                  ('GOG', Path(d) / 'GOG Games' / NAME)]
    out, seen = [], set()
    for store, p in found:
        key = os.path.normcase(os.path.normpath(str(p)))
        try:
            if key not in seen and valid(p):
                seen.add(key)
                out.append((store, str(Path(os.path.normpath(str(p))))))
        except OSError:
            pass
    return out


def exe_version(exe):
    """The version text stored inside NMS.exe."""
    try:
        data = Path(exe).read_bytes()
    except OSError:
        return ''
    key = 'ProductVersion'.encode('utf-16le')
    i = data.rfind(key)
    while i >= 0:
        text = data[i + len(key):i + len(key) + 80].decode('utf-16le', 'ignore').lstrip('\0')
        value = text.split('\0')[0].strip()
        if re.fullmatch(r'[0-9][0-9A-Za-z.,_ \-]{0,30}', value):
            return value
        i = data.rfind(key, 0, i)
    return ''


def info(path, cache):
    path = Path(path)
    exe = path / 'Binaries' / 'NMS.exe'
    if not exe.is_file():
        exe = next((path / 'Binaries').glob('*.exe'), exe)
    out = {'path': str(path), 'exe': exe.name, 'version': '', 'exeDate': 0, 'exeSize': 0, 'store': 'Unknown',
           'steamBuild': '', 'steamUpdated': 0, 'size': 0, 'paks': 0, 'pakSize': 0, 'helpers': []}
    try:
        st = exe.stat()
        stamp = '%d-%d' % (st.st_size, int(st.st_mtime))
        if cache.get('stamp') != stamp:
            cache.update(stamp=stamp, version=exe_version(exe))
        out.update(version=cache.get('version', ''), exeDate=st.st_mtime, exeSize=st.st_size)
    except OSError:
        pass
    low = str(path).lower()
    manifest = path.parent.parent / ('appmanifest_%s.acf' % APPID)
    try:
        text = manifest.read_text(encoding='utf-8', errors='replace')
        value = lambda k: (re.search(r'"%s"\s+"(\d+)"' % k, text, re.I) or [0, ''])[1]
        out.update(store='Steam', steamBuild=value('buildid'), steamUpdated=int(value('LastUpdated') or 0),
                   size=int(value('SizeOnDisk') or 0))
    except OSError:
        if 'steamapps' in low or (path / 'Binaries' / 'steam_api64.dll').is_file():
            out['store'] = 'Steam'
        if any(path.glob('goggame-*')) or (path / 'Binaries' / 'Galaxy64.dll').is_file():
            out['store'] = 'GOG'
        if 'xboxgames' in low or 'windowsapps' in low:
            out['store'] = 'Xbox / Game Pass'
    try:
        paks = [p.stat().st_size for p in (path / 'GAMEDATA' / 'PCBANKS').glob('*.pak')]
        out.update(paks=len(paks), pakSize=sum(paks))
        out['helpers'] = sorted(p.name for p in (path / 'Binaries').iterdir()
                                if re.sub(r'\.off(-mod)?$', '', p.name.lower()) in
                                ('version.dll', 'winmm.dll', 'dinput8.dll', 'dxgi.dll', 'xinput9_1_0.dll') or
                                p.suffix.lower() in ('.asi', '.mods'))
    except OSError:
        pass
    return out
