"""Some mods are not game files: they only work when a separate helper program is installed. Standard library only."""
import re
import time
from pathlib import Path

NOZA = {'id': 'nozavolochen', 'name': 'Nozavolochen', 'nexus': '4700',
        'site': 'https://www.nexusmods.com/nomanssky/mods/4700',
        'file': 'xinput9_1_0.dll',
        'how': 'Download "Nozavolochen Framework" from its Nexus page, then press Install in the Downloads tab. It puts xinput9_1_0.dll in the game\'s Binaries folder.'}
ASI = {'id': 'asi', 'name': 'ASI loader', 'nexus': '', 'site': 'https://github.com/ThirteenAG/Ultimate-ASI-Loader',
       'file': 'winmm.dll',
       'how': 'This mod is an .asi file. It needs an "ASI loader" in the game\'s Binaries folder. '
              'Follow the instructions on the mod\'s own page.'}
GHAZI = {'id': 'ghaziao', 'name': 'GhaziAO Core', 'nexus': '4874',
         'site': 'https://www.nexusmods.com/nomanssky/mods/4874', 'file': 'winmm.dll',
         'how': 'The GhaziAO mods do nothing without it. Download "GhaziAOCore" from its Nexus page, then press Install in the Downloads tab. It is one file (winmm.dll) that goes in the Binaries folder.'}
# GhaziAO mods that need Core, by Nexus number and by folder name (their Nexus pages do not say so)
NEEDS_GHAZI = {'4870': 'fastboot', '4875': 'betterrefiners', '4876': 'dialogueskip', '4881': 'quickfeet', '4885': 'scannerandvisor'}
# mods that need Nozavolochen but whose files do not show it (from its Nexus page: "Mods using this mod")
NEEDS_NOZA = {'4697': 'biggeritemgrids', '4706': 'introskip', '4707': 'modwarningskip', '4721': 'updatenotesskip', '4741': 'nearbywarpcountdownskip'}
# mods that bring their own program file, by Nexus number: (name, file in Binaries). Found by themselves even if the mod was installed some other way
OWN_FILES = {'4860': ('Realistic Star Systems', 'xinput9_1_0.dll')}
ASI_NAMES = ('winmm.dll', 'dinput8.dll', 'version.dll', 'dxgi.dll', 'xinput9_1_0.dll')


def _read(path, limit=8 * 1024 * 1024):
    try:
        with open(path, 'rb') as f:
            return f.read(limit)
    except OSError:
        return b''


def needed(files, toml_text):
    """Which helpers a mod folder needs, from the files in it."""
    low = [f.lower() for f in files if not f.lower().endswith('.hidden')]
    out = []
    if 'mod.toml' in low and re.search(r'^\s*\[mod\]', toml_text, re.M):
        out.append('nozavolochen')
    elif any(f.endswith('.dll') for f in low):
        out.append('nozavolochen')           # it also loads plain .dll mods from the MODS folder
    if any(f.endswith('.asi') for f in low):
        out.append('asi')
    return out


def last_run(binaries):
    """What the Nozavolochen log says about the last game start."""
    text = _read(binaries / 'nozavolochen' / 'nozavolochen.log', 200000).decode('utf-8', 'replace') or \
        _read(binaries / 'nozavolochen.log', 200000).decode('utf-8', 'replace')
    if not text:
        return {}
    cut = text.rfind('nozavolochen proxy')
    text = text[cut:] if cut >= 0 else text
    find = lambda rx: (re.search(rx, text, re.M) or [0, ''])[1].strip()
    results = {m[1]: (m[2] == 'applied', (m[3] or '').strip(' -\r\n\t'))
               for m in re.finditer(r'^\s+([\w.\-]+): (applied|NOT APPLIED)\b(.*)$', text, re.M)}
    return {'version': find(r'^\s*loader:\s*([\d.]+)'), 'time': find(r'^time\s*:\s*(.+)$'), 'results': results}


def by_name(folder, nexus):
    """Helpers a mod needs that its files do not show."""
    flat = re.sub(r'[^a-z0-9]+', '', folder.lower())
    out = []
    if str(nexus) in NEEDS_GHAZI or (not nexus and any(n in flat or n.replace('and', '') in flat for n in NEEDS_GHAZI.values())):
        out.append('ghaziao')
    if str(nexus) in NEEDS_NOZA or (not nexus and any(n in flat for n in NEEDS_NOZA.values())):
        out.append('nozavolochen')
    return out


def _status_on(game, kind):
    binaries = Path(game) / 'Binaries'
    if kind == 'ghaziao':
        return dict(GHAZI, installed=core_installed(game), blocked='', version='', time='', results={})
    if kind == 'nozavolochen':
        info = dict(NOZA, installed=False, blocked='', version='', time='', results={})
        dll = binaries / NOZA['file']
        if dll.is_file():
            if b'nozavolochen' in _read(dll):
                run = last_run(binaries)
                info.update(installed=True, version=run.get('version', ''), time=run.get('time', ''),
                            results=run.get('results', {}))
            else:
                info['blocked'] = ('Another program already uses the file name xinput9_1_0.dll in Binaries. '
                                   'Only one of the two can be there. Check the pages of both mods.')
        return info
    info = dict(ASI, installed=False, blocked='', version='', time='', results={})
    for name in ASI_NAMES:
        data = _read(binaries / name)
        if b'Ultimate ASI Loader' in data or b'Ultimate-ASI-Loader' in data or \
                'Ultimate ASI Loader'.encode('utf-16le') in data:
            info.update(installed=True, file=name)
            break
    return info


def patch_ids(toml_text):
    own = re.search(r'^\s*\[mod\]\s*\n(?:(?!\[).*\n)*?\s*id\s*=\s*"([^"]+)"', toml_text, re.M)
    return [i for i in re.findall(r'^\s*id\s*=\s*"([^"]+)"', toml_text, re.M) if not own or i != own[1]]


CORE_FILE = 'winmm.dll'
CORE_MARK = b'GhaziAO Core'


def is_core(data):
    return CORE_MARK in data


def core_installed(game):
    """GhaziAO Core is one file, winmm.dll, in the game's Binaries folder."""
    return is_core(_read(Path(game) / 'Binaries' / CORE_FILE))


OFF_OWN = '.off-mod'   # a mod's own helper file, switched off (so it never shares a name with a switched-off known helper)
OFF = '.off'          # a switched-off helper keeps its file name plus .off, so the game does not load it


def _marks(kind):
    if kind.startswith('own:'):
        return [b'']                      # any file with that name (it came with a mod the user installed)
    return {'ghaziao': [CORE_MARK], 'nozavolochen': [b'nozavolochen'],
            'asi': [b'Ultimate ASI Loader', b'Ultimate-ASI-Loader', 'Ultimate ASI Loader'.encode('utf-16le')]}[kind]


def _names(kind):
    if kind.startswith('own:'):
        return [kind[4:]]
    return {'ghaziao': [CORE_FILE], 'nozavolochen': [NOZA['file']], 'asi': list(ASI_NAMES)}[kind]


def locate(game, kind):
    """(path, is_on) of the helper's file in Binaries, or (None, False)."""
    binaries = Path(game) / 'Binaries'
    for suffix, on in (('', True), (OFF, False)):
        for name in _names(kind):
            path = binaries / (name + suffix)
            if path.is_file():
                data = _read(path)
                if any(m in data for m in _marks(kind)):
                    return path, on
    return None, False


def status(game, kind):
    if kind.startswith('own:'):
        path, on = locate(game, kind)
        return {'id': kind, 'installed': bool(path and on), 'off': bool(path and not on), 'blocked': '', 'version': '', 'time': '', 'results': {}}
    info = _status_on(game, kind)
    if not info['installed']:
        path, on = locate(game, kind)
        info['off'] = bool(path and not on)
        if info['off']:
            info['blocked'] = ''
            info['file'] = path.name[:-len(OFF)]      # the ASI loader can use one of several file names
    else:
        info['off'] = False
    return info


def set_on(game, kind, on):
    path, now = locate(game, kind)
    if not path:
        raise OSError('not found')
    if on and not now:
        target = path.with_name(path.name[:-len(OFF)])
        if target.exists():
            raise OSError('A file called %s is already there.' % target.name)
        path.rename(target)
    elif not on and now:
        path.rename(path.with_name(path.name + OFF))


def remove(game, kind, keep):
    """Move the helper's file out of Binaries into the keep folder (so it can be recovered)."""
    path, _ = locate(game, kind)
    if not path:
        raise OSError('not found')
    keep = Path(keep)
    keep.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.move(str(path), str(keep / path.name))


def sha(path):
    import hashlib
    return hashlib.sha256(_read(path, 64 * 1024 * 1024)).hexdigest()


def known_helper(files):
    """If an archive's only program file is a known helper's own file, which helper it is."""
    progs = [p for p in files if p.is_file() and p.suffix.lower() in ('.exe', '.dll', '.asi', '.bat', '.cmd', '.ps1', '.vbs', '.scr', '.msi')]
    if len(progs) != 1:
        return None
    data = _read(progs[0])
    for kind in ('ghaziao', 'nozavolochen'):
        if progs[0].name.lower() in [n.lower() for n in _names(kind)] and any(m in data for m in _marks(kind)):
            return kind, progs[0]
    return None
