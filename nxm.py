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
from paths import DATA, HERE, INSTALLED  # noqa: E402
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


def window_open():
    port = load('running.json').get('port')
    if not port:
        return False
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://127.0.0.1:%d/alive' % int(port), timeout=2) as r:
            a = json.loads(r.read())
        return a.get('app') == 'nms-mod-manager'     # the running manager shows the small window itself
    except Exception:
        return False


def start_app():
    if INSTALLED:
        subprocess.Popen([sys.executable, str(HERE / 'app.py')])
        return
    bat = next(HERE.glob('Start_*.bat'), None)
    if os.name == 'nt' and bat:
        os.startfile(str(bat))  # noqa


def main(url):
    found = NXM.match(url)
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / 'lastlink.json').write_text(json.dumps({'time': time.time(), 'link': url.split('?')[0][:200]}), encoding='utf-8')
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
        (DATA / 'test.ok').write_text('ok', encoding='utf-8')     # the manager then shows a test window
    (DATA / 'inbox').mkdir(parents=True, exist_ok=True)
    tmp = DATA / 'inbox' / ('%d.tmp' % time.time_ns())
    tmp.write_text(url, encoding='utf-8')
    tmp.rename(tmp.with_suffix('.txt'))
    if not window_open():
        start_app()


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else '')
