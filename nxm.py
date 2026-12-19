"""Windows runs this when you press "Mod Manager Download" on a Nexus page."""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import DATA, HERE, HOME, INSTALLED, _pointed  # noqa: E402
NXM = re.compile(r'^nxm://([A-Za-z0-9_.\-]+)/[A-Za-z0-9_.~/?=&%+\-]*$', re.I)


def message(text):
    if os.name == 'nt':
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, 'GA Mod Manager', 0x40)
    else:
        print(text)


def load(name):
    try:
        return json.loads((DATA / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def running_in(folder):
    """Is a manager running that keeps its data in this folder?"""
    try:
        port = json.loads((folder / 'running.json').read_text(encoding='utf-8')).get('port')
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://127.0.0.1:%d/alive' % int(port), timeout=2) as r:
            return json.loads(r.read()).get('app') == 'nms-mod-manager'     # the running manager shows the small window itself
    except Exception:
        return False


def running_data():
    """Data folder of the manager that is open right now (this copy's, the installed one's, or the last plain-folder copy's)."""
    for folder in dict.fromkeys(f for f in (DATA, HOME / 'data', _pointed()) if f):
        if running_in(folder):
            return folder
    return None


def start_app():
    """Start the manager without a console window. Never through the .bat file (that opens a black cmd window)."""
    flags = 0x08000000 | 0x00000008 if os.name == 'nt' else 0          # no window, detached
    exe = Path(sys.executable)
    quiet = exe.with_name('pythonw.exe')
    subprocess.Popen([str(quiet if quiet.is_file() else exe), str(HERE / 'app.py')], creationflags=flags, close_fds=True)


def main(url):
    found = NXM.match(url)
    target = running_data()            # a manager that is already open gets the link, whichever copy it is
    data = target or DATA
    data.mkdir(parents=True, exist_ok=True)
    (data / 'lastlink.json').write_text(json.dumps({'time': time.time(), 'link': url.split('?')[0][:200]}), encoding='utf-8')
    if not found:
        return message('That download link is not valid.')
    if found.group(1).lower() != 'nomanssky':
        # another game: hand it to whatever handled these links before
        previous = (load('config.json').get('nxm_prev') or {}).get('command')
        if not previous:
            return message('This link is for another game, and no other program was set up for it.')
        command = previous.replace('%1', url) if '%1' in previous else '%s "%s"' % (previous, url)
        subprocess.Popen(command)
        return
    if url.rstrip('/').lower() == 'nxm://nomanssky/test':
        (data / 'test.ok').write_text('ok', encoding='utf-8')     # the manager then shows a test window
    (data / 'inbox').mkdir(parents=True, exist_ok=True)
    tmp = data / 'inbox' / ('%d.tmp' % time.time_ns())
    tmp.write_text(url, encoding='utf-8')
    tmp.rename(tmp.with_suffix('.txt'))
    if not target:
        start_app()


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else '')
