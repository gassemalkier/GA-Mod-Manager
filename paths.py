"""Where this copy keeps its things. An installed copy keeps your data outside the program folder."""
import json
import os
import re
import shutil
import threading
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
INSTALLED = (HERE / 'installed.flag').is_file()
HOME = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'GA Mod Manager'
DATA = HOME / 'data' if INSTALLED else HERE / 'data'
POINTER = HOME / 'last_loose.txt'       # the last copy run from a plain folder, so setup can take over its data


def _pointed():
    try:
        return Path(POINTER.read_text(encoding='utf-8').strip())
    except OSError:
        return None


def _registered():
    """Data folder of an older plain-folder copy that owns the Nexus download button."""
    if os.name != 'nt':
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r'nxm\shell\open\command') as k:
            command = winreg.QueryValueEx(k, '')[0]
    except OSError:
        return None
    found = re.search(r'"([^"]*ModManager_v\d+)[\\/]nxm\.py"', command, re.I)
    return Path(found.group(1)) / 'data' if found else None


def _own_number():
    found = re.search(r'ModManager_v(\d+)$', HERE.name)
    return int(found.group(1)) if found else -1


def older_data():
    """Folders an older copy may have left data in, best first."""
    if INSTALLED:
        return [p for p in (_pointed(), _registered()) if p]
    return [HERE.parent / ('ModManager_v%d' % n) / 'data' for n in range(99, 0, -1) if n != _own_number()]


def prepare():
    if not DATA.exists():
        for source in older_data():
            if source.is_dir():
                shutil.copytree(source, DATA, ignore=shutil.ignore_patterns('running.json', 'updates'))
                break
    DATA.mkdir(parents=True, exist_ok=True)
    if not INSTALLED:
        try:
            HOME.mkdir(parents=True, exist_ok=True)
            POINTER.write_text(str(DATA), encoding='utf-8')
        except OSError:
            pass


def close_others(include_own=False):
    """Another copy still running would catch the same downloads, so ask it to close."""
    folders = [DATA] if include_own else []      # only this copy, for setup and uninstall; no hunting for old versions
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def ask(folder):
        try:
            run = json.loads((folder / 'running.json').read_text(encoding='utf-8'))
            opener.open(urllib.request.Request('http://127.0.0.1:%d/api/quit' % int(run['port']), b'{}',
                        {'X-Token': str(run['token']), 'Content-Type': 'application/json'}), timeout=0.6)
        except Exception:
            pass

    todo = []
    for folder in dict.fromkeys(f for f in folders if f):
        if not include_own and folder.resolve() == DATA.resolve():
            continue
        if (folder / 'running.json').is_file():      # old copies that never ran have nothing to close
            todo.append(folder)
    threads = [threading.Thread(target=ask, args=(f,), daemon=True) for f in todo]   # all at once, not one by one
    for t in threads:
        t.start()
    for t in threads:
        t.join(1.5)
