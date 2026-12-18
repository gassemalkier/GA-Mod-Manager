"""Some mods are not game files: they only work when a separate helper program is installed. Standard library only."""
import re
import time
from pathlib import Path

NOZA = {'id': 'nozavolochen', 'name': 'Nozavolochen', 'nexus': '4700',
        'site': 'https://www.nexusmods.com/nomanssky/mods/4700',
        'file': 'xinput9_1_0.dll',
        'how': 'Download it from Nexus, open the zip, and copy xinput9_1_0.dll into the game\'s Binaries folder.'}
ASI = {'id': 'asi', 'name': 'ASI loader', 'nexus': '', 'site': 'https://github.com/ThirteenAG/Ultimate-ASI-Loader',
       'file': 'winmm.dll',
       'how': 'This mod is an .asi file. It needs an "ASI loader" in the game\'s Binaries folder. '
              'Follow the instructions on the mod\'s own page.'}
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


def status(game, kind):
    binaries = Path(game) / 'Binaries'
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
