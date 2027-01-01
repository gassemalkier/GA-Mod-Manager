"""GA Mod Manager - local web server and window. Standard library only."""
import csv
import json
import re
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import engine
import extras
import game as nmsgame
import nexus
import paths
import update
import mod_updates

VERSION = '1.0.4'
HERE = paths.HERE
DATA = paths.DATA
if '--quit' in sys.argv:                     # used by setup before it replaces files
    paths.close_others(include_own=True)
    sys.exit(0)
paths.prepare()
if sys.stderr is None:                      # started without a console window: keep messages in a file
    sys.stdout = sys.stderr = open(DATA / 'app.log', 'w', encoding='utf-8', buffering=1)
def log_error(action, error):
    """Every error the manager shows is also written to data/errors.log (kept short), so a problem can be traced later."""
    try:
        path = DATA / 'errors.log'
        if path.is_file() and path.stat().st_size > 200_000:
            path.write_text(path.read_text('utf-8', 'replace')[-100_000:], 'utf-8')
        with open(path, 'a', encoding='utf-8') as f:
            f.write('%s  %s  %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), action, error))
    except OSError:
        pass


TOKEN = secrets.token_urlsafe(24)
MAX_UPLOAD = 2 * 1024 ** 3
LOCK = threading.Lock()
last_seen = time.time()


def make_manager():
    m = engine.Manager(None, DATA)
    path = os.environ.get('NMS_DIR') or m.load_json('config.json', {}).get('game')
    if not m.valid_game(path):
        found = nmsgame.find()
        path = found[0][1] if found else path
        if found:
            remember_game(m, path)
    m.game = Path(path) if path else None
    return m


def remember_game(m, path):
    config = m.load_json('config.json', {})
    config['game'] = str(path)
    m.save_json('config.json', config)


def game_facts():
    cache = manager.load_json('gamecache.json', {})
    out = nmsgame.info(manager.game, cache)
    seen = cache.get('seen')
    if out['version'] and seen != out['version']:
        if seen:
            cache['updatedFrom'] = seen
        cache['seen'] = out['version']
    manager.save_json('gamecache.json', cache)
    out['updatedFrom'] = cache.get('updatedFrom', '')
    out['running'] = manager.game_running()
    out['modsFolder'] = str(manager.mods_dir)
    out['sevenZip'] = bool(engine.seven_zip())
    return out


def make_shortcut():
    """A Desktop shortcut with the logo that opens the manager without a black window."""
    if os.name != 'nt':
        raise engine.ModError('This only works on Windows.')
    quiet = Path(sys.executable).with_name('pythonw.exe')
    values = dict(os.environ, GA_TARGET=str(quiet if quiet.is_file() else sys.executable),
                  GA_APP=str(HERE / 'app.py'), GA_DIR=str(HERE), GA_ICON=str(HERE / 'GA_logo.ico'))
    values['GA_NAME'] = 'GA Mod Manager.lnk'
    code = ("$l=(New-Object -ComObject WScript.Shell).CreateShortcut("
            "(Join-Path ([Environment]::GetFolderPath('Desktop')) $env:GA_NAME));"
            "$l.TargetPath=$env:GA_TARGET;$l.Arguments=[char]34+$env:GA_APP+[char]34;"
            "$l.WorkingDirectory=$env:GA_DIR;$l.IconLocation=$env:GA_ICON;$l.Save()")
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', code], env=values,
                           capture_output=True, timeout=30, creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired):
        r = None
    if r is None or r.returncode != 0:
        raise engine.ModError('Windows could not make the shortcut. Use the Start file instead.')


def browse_folder(title="Choose the No Man's Sky folder"):
    """A normal Windows "choose folder" window."""
    title = str(title or '')[:80].replace('"', '').replace("'", '').replace('\\', '')
    code = ('import tkinter as t,tkinter.filedialog as f,sys;r=t.Tk();r.withdraw();r.attributes("-topmost",1);'
            'sys.stdout.buffer.write(f.askdirectory(title="%s").encode("utf-8"))' % title)
    exe = Path(sys.executable)
    console = exe.with_name('python.exe')
    try:
        r = subprocess.run([str(console if console.is_file() else exe), '-c', code], capture_output=True, timeout=600,
                           creationflags=0x08000000 if os.name == 'nt' else 0)
    except (OSError, subprocess.TimeoutExpired):
        raise engine.ModError('The folder window could not be opened. Paste the folder path instead.')
    if r.returncode != 0:
        raise engine.ModError('The folder window could not be opened. Paste the folder path instead.')
    return r.stdout.decode('utf-8', 'replace').strip()


manager = make_manager()
nx = nexus.Nexus(manager)
nx.auto = mod_updates.ModUpdates(nx, LOCK)


def nexus_api(action, body):
    if action == 'nx-status':
        return nx.status()
    if action == 'nx-connect':
        nx.connect(body['key'])
        nx.auto.changed()
        return nx.status()
    if action == 'nx-disconnect':
        nx.disconnect()
        return nx.status()
    if action == 'nx-keypage':
        webbrowser.open(nexus.KEY_PAGE)
    elif action == 'nx-list':
        return nx.browse(body['kind'])
    elif action == 'nx-search':
        return nx.search(body['q'])
    elif action == 'nx-pics':
        return nx.pictures(body['ids'])
    elif action == 'nx-mod':
        return nx.mod(body['id'])
    elif action == 'nx-download':
        return nx.start(body['id'], body['file'])
    elif action == 'nx-web':
        if body.get('search') is not None:
            webbrowser.open(nexus.SITE + '/search/?gsearch=' + quote(body['search'][:80]) + '&gsearchtype=mods')
        else:
            webbrowser.open('%s/mods/%d?tab=files&file_id=%d&nmm=1' % (nexus.SITE, int(body['id']), int(body['file'])))
    elif action == 'nx-handler':
        nx.set_handler(bool(body['on']))
        return nx.status()
    elif action == 'nx-autolaunch':
        nx.set_autolaunch(bool(body['on']))
        return nx.status()
    elif action == 'nx-poll':
        return dict(nx.poll(), autoMods=nx.auto.status())
    elif action == 'nx-handled':
        nx.handled(body['job'])
    elif action == 'nx-deletefile':
        nx.delete_file(body['job'])
    elif action == 'nx-dismiss':
        nx.dismiss(body['job'])
    elif action == 'nx-social':
        return nx.social(True)
    elif action == 'nx-url':
        if not str(body['url']).startswith('https://'):
            raise engine.ModError('That address cannot be opened.')
        webbrowser.open(body['url'][:500])
    elif action == 'nx-requirements':
        with LOCK:
            found = manager.last or manager.scan()
        return nx.requirements(found['mods'], found['helpers'], bool(body.get('refresh')))
    elif action == 'nx-endorse':
        return nx.endorse(body['id'], bool(body['on']), body.get('version', ''))
    elif action == 'nx-track':
        return nx.track(body['id'], bool(body['on']))
    elif action == 'nx-vote':
        webbrowser.open('%s/mods/%d' % (nexus.SITE, int(body['id'])))
    elif action == 'nx-window':
        open_popup(body['job'])
    elif action == 'pop-get':
        j = nx.job(body['job'])
        cats = sorted({'Audio', 'Gameplay', 'Graphics', 'Interface', 'Ships & flight', 'Sky & space', 'Other'})
        return {'job': dict(j) if j else None, 'folder': str(manager.downloads_dir()), 'categories': cats,
                'ontop': nx.options()['ontop'],
                'running': manager.game_running()}
    elif action in ('pop-start', 'pop-later', 'pop-install'):
        j = nx.job(body['job'])
        if not j:
            raise engine.ModError('This download is no longer in the list.')
        j['category'] = str(body.get('category', j['category']))[:40]
        j['note'] = str(body.get('note', j['note']))[:2000]
        if action == 'pop-start':
            nx.begin(j['id'])
        elif action == 'pop-later':
            j['handled'] = True
            nx.save_jobs()
        else:
            with LOCK:
                result = manager.install(Path(j['file']).name, manager.download_path(j['file']),
                                         bool(body.get('replace')), body.get('pick') or None, bool(body.get('native')))
                if 'installed' in result:
                    for name in result.get('mods', result['installed']):
                        if j['category']:
                            manager.set_meta(name.upper(), {'category': j['category']})
                        if j['note']:
                            manager.set_note(name.upper(), j['note'])
                    j.update(installed=', '.join(result['installed']), handled=True)
                    nx.save_jobs()
            return result
    elif action == 'nx-cancel':
        nx.cancel(body['job'])
    elif action == 'nx-retry':
        return nx.retry(body['job'])
    elif action == 'nx-link':
        nx.ask(*nexus.parse_nxm(body['url']))
        return {}
    elif action == 'nx-test':
        page = nx.test_link()
        if os.name == 'nt':
            os.startfile(str(page))  # noqa: opens in the normal browser
    elif action == 'nx-showtest':
        nx.test_window()
    elif action == 'nx-testresult':
        return nx.test_result()
    elif action == 'nx-updates':
        return nx.auto.check()
    else:
        raise engine.ModError('Unknown action.')
    return {}


last_report = ''
newest = None


def update_api(action, body):
    global newest
    if action == 'up-check':
        if newest is None or body.get('force') or newest['state'] == 'offline':
            newest = update.check(VERSION)
        return dict(newest, installed=paths.INSTALLED, windows=os.name == 'nt')
    if action == 'up-page':
        webbrowser.open(newest.get('page', update.PAGE) if newest else update.PAGE)
        return {}
    if action == 'up-install':
        if not newest or newest['state'] != 'new':
            raise engine.ModError('Check for a new version first.')
        target = update.download(newest, DATA / 'updates', VERSION)
        if os.name == 'nt':
            os.startfile(str(target))  # noqa: the normal setup window
        return {'file': target.name}
    raise engine.ModError('Unknown action.')


ARCHIVE_EXT = ('.zip', '.rar', '.7z')


def open_archives(m):
    """Archives that are open right now in WinRAR or 7-Zip (their command line names the file; the window title is the fallback).
    Used when a file dragged out of those programs cannot be read by the browser."""
    if os.name != 'nt':
        return []
    found = []

    def add(text):
        path = Path(text.strip().strip('"'))
        if not path.is_absolute():
            path = next((p for _, p, _ in m.archives() if p.name.lower() == path.name.lower()), path)
        if path.is_absolute() and path.suffix.lower() in ARCHIVE_EXT and path.is_file() and str(path) not in found:
            found.append(str(path))

    try:
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command',
                            "Get-CimInstance Win32_Process -Filter \"Name='WinRAR.exe' OR Name='7zFM.exe'\" | ForEach-Object { $_.CommandLine }"],
                           capture_output=True, text=True, errors='replace', timeout=20, creationflags=0x08000000)
        for line in r.stdout.splitlines():
            for arg in re.findall(r'"([^"]+)"|(\S+)', line):
                add(arg[0] or arg[1])
    except (OSError, subprocess.SubprocessError):
        pass
    if not found:
        for exe in ('WinRAR.exe', '7zFM.exe'):
            try:
                r = subprocess.run(['tasklist', '/v', '/fo', 'csv', '/nh', '/fi', 'IMAGENAME eq ' + exe], capture_output=True,
                                   text=True, errors='replace', timeout=15, creationflags=0x08000000)
            except (OSError, subprocess.SubprocessError):
                continue
            for row in csv.reader(r.stdout.splitlines()):
                if len(row) >= 9 and row[0].lower() == exe.lower():
                    title = re.sub(r'\s*(?:-\s*(?:WinRAR|7-Zip).*|\(evaluation copy\).*)$', '', row[-1].strip()).rstrip('\\')
                    add(title)
    return found


def api(action, body):
    m = manager
    if action == 'scan':
        m.autolink()
        out = dict(m.scan(), version=VERSION, prefs=m.load_json('prefs.json', {}))
        if not out.get('needGame'):
            out['guard'] = extras.guard_state(m)
        out['welcome'] = not m.load_json('config.json', {}).get('welcomed')
        return out
    if action == 'prefs':
        m.save_json('prefs.json', {'panel': max(300, min(1000, int(body['panel'])))})
        return {}
    if action == 'ping':
        return {'running': m.game_running()}
    if action == 'game':
        path = nmsgame.normalise(body['path'])
        if not path:
            raise engine.ModError("That folder does not look like No Man's Sky (it needs GAMEDATA and Binaries inside).")
        m.game, m.last = path, None
        remember_game(m, path)
        nx.auto.changed()
        m.save_json('gamecache.json', {})
        m.save_json('guard.json', {})
        return {}
    if action == 'game-find':
        return {'found': nmsgame.find(), 'current': str(m.game or '')}
    if action == 'game-info':
        if not m.valid_game():
            raise engine.ModError('Game folder is not set.')
        return game_facts()
    if action == 'unlinked':
        return {'mods': m.unlinked()}
    if action == 'link':
        m.link_mod(body['mod'], body['address'])
        return {}
    if action == 'own':
        m.mark_own(body['mod'], body['own'])
        return {}
    if action == 'options':
        if not body.get('name'):
            return nx.options()
        options = nx.set_option(body['name'], body['value'])
        if body['name'] == 'autoMods':
            nx.auto.changed()
        return options
    if action == 'pause-update':
        m.mod_folder(body['mod'])
        m.set_meta(body['mod'], {'paused': bool(body['paused'])})
        nx.auto.changed()
        return {}
    if action == 'shortcut':
        make_shortcut()
        return {}
    if action == 'open-binaries':
        if os.name == 'nt':
            os.startfile(str(m.game / 'Binaries'))  # noqa
        return {}
    if action == 'welcomed':
        config = m.load_json('config.json', {})
        config['welcomed'] = True
        m.save_json('config.json', config)
        return {}
    if action == 'quit':
        def finish():
            time.sleep(0.5)
            with LOCK:
                os._exit(0)
        threading.Thread(target=finish, daemon=True).start()
        return {}
    if not m.valid_game():
        raise engine.ModError('Game folder is not set.')
    if action == 'apply':
        m.apply(body['order'], body['disableAll'], body.get('stamp'), body.get('clean', False))
    elif action == 'guard-off':
        return extras.guard_off(m)
    elif action == 'guard-restore':
        return extras.guard_restore(m)
    elif action == 'guard-ok':
        extras.guard_ok(m)
    elif action == 'setup-export':
        return extras.export_setup(m, body['order'], VERSION)
    elif action == 'setup-compare':
        return extras.compare_setup(m, str(body['text']))
    elif action == 'report':
        global last_report
        out = extras.report(m, VERSION, str(body.get('words', '')))
        last_report = out['file']
        return out
    elif action == 'report-show':
        if os.name == 'nt' and last_report and os.path.isfile(last_report):
            subprocess.Popen('explorer /select,"%s"' % last_report)
    elif action == 'note':
        m.set_note(body['mod'], body['note'])
    elif action == 'reviewed':
        m.set_reviewed(body['key'], body.get('sig'))
    elif action == 'profiles':
        return {'profiles': m.profiles()}
    elif action == 'profile-save':
        m.save_profile(body['name'], body['order'])
    elif action == 'profile-delete':
        m.delete_profile(body['name'])
    elif action == 'history':
        return {'backups': m.backups(), 'removed': m.removed(), 'copies': m.copies()}
    elif action == 'backup-restore':
        m.restore_backup(body['name'])
    elif action == 'helper-switch':
        return m.helper_switch(str(body['kind']), bool(body['on']))
    elif action == 'helper-together':
        return m.helper_together(str(body['kind']), bool(body['on']))
    elif action == 'helper-remove':
        m.helper_remove(str(body['kind']))
    elif action == 'remove':
        m.remove(body['mod'])
    elif action == 'remove-many':
        return m.remove_many([str(i) for i in body['mods']])
    elif action == 'send-many':
        return m.send_many([str(i) for i in body['mods']], body['dest'], bool(body['move']))
    elif action == 'mod-restore':
        m.restore_mod(body['slot'], body['folder'])
    elif action == 'downloads':
        return m.downloads()
    elif action == 'downloads-folder':
        m.set_downloads(body['path'])
    elif action == 'download-install':
        path = m.download_path(body['file'])
        if engine.archive_state(path) == 'writing':
            raise engine.ModError('This file is still being downloaded. Wait until your browser says it is finished, then press Install again.')
        result = m.install(body['file'], path, body.get('replace', False), body.get('pick'), bool(body.get('native')))
        if 'installed' in result:
            nx.forget_file(body['file'], installed=True)
        return result
    elif action == 'download-delete':
        m.delete_download(body['file'])
        nx.forget_file(body['file'])
    elif action == 'winrar-archives':
        return {'files': open_archives(m)}
    elif action == 'install-open-archive':
        path = str(body.get('path', ''))
        if path not in open_archives(m):          # only an archive that is open in WinRAR / 7-Zip right now
            raise engine.ModError('That archive is not open in WinRAR or 7-Zip any more.')
        return m.install(Path(path).name, Path(path), body.get('replace', False), body.get('pick'), bool(body.get('native')))
    elif action == 'download-folder-open':
        if os.name == 'nt':
            os.startfile(str(m.downloads_dir()))  # noqa
    elif action == 'info':
        m.edit_info(body['mod'], body['category'], body['version'], body['nexus'])
    elif action == 'rename':
        return m.rename(body['mod'], body['name'])
    elif action == 'copy':
        m.copy_mod(body['mod'])
    elif action == 'copy-use':
        m.use_copy(body['slot'], body['folder'])
        nx.auto.restored(body['folder'])
    elif action == 'hide':
        m.hide_file(body['mod'], body['file'], body['hide'])
    elif action == 'layout':
        m.save_layout(body['seps'], body['view'])
    elif action == 'play':
        # Steam copies start through Steam; GOG and Xbox copies start their own NMS.exe
        if os.name == 'nt':
            facts = nmsgame.info(manager.game, {})
            if facts['store'] == 'Steam':
                os.startfile('steam://rungameid/275850')  # noqa
                return {'how': 'Steam'}
            exe = Path(manager.game) / 'Binaries' / facts['exe']
            try:
                subprocess.Popen([str(exe)], cwd=str(exe.parent))
            except OSError:
                raise engine.ModError('The game could not be started from here. Start it from %s.' % (
                    'the Xbox app' if 'Xbox' in facts['store'] else 'your game launcher'))
            return {'how': facts['store']}
    elif action == 'nexus':
        n = str(int(body['id']))
        webbrowser.open('https://www.nexusmods.com/nomanssky/mods/' + n)
    elif action == 'open':
        target = m.mod_folder(body['mod']) if body.get('mod') else m.mods_dir
        if os.name == 'nt':
            os.startfile(str(target))  # noqa: opens Explorer
    else:
        raise engine.ModError('Unknown action.')
    return {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, content, kind='application/json'):
        if not isinstance(content, bytes):
            content = json.dumps(content).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(content)

    def local(self):
        port = self.server.server_address[1]
        return self.headers.get('Host') in ('127.0.0.1:%d' % port, 'localhost:%d' % port)

    def do_GET(self):
        if self.local() and self.path == '/alive':
            return self.send(200, {'app': 'nms-mod-manager', 'version': VERSION, 'quiet': int(time.time() - last_seen)})
        if self.local() and urlparse(self.path).path == '/popup':
            return self.send(200, (HERE / 'popup.html').read_bytes(), 'text/html')
        if self.local() and urlparse(self.path).path == '/':
            return self.send(200, (HERE / 'ui.html').read_bytes(), 'text/html')
        self.send(404, {'error': 'Not found'})

    def do_POST(self):
        global last_seen
        if not self.local() or not secrets.compare_digest(self.headers.get('X-Token', ''), TOKEN):
            return self.send(403, {'error': 'This window is out of date. Close it and start the manager again.'})
        last_seen = time.time()
        url = urlparse(self.path)
        action = url.path.rsplit('/', 1)[-1]
        try:
            length = int(self.headers.get('Content-Length') or 0)
            if action == 'install':
                if length > MAX_UPLOAD:
                    raise engine.ModError('File is too large.')
                q = parse_qs(url.query)
                with tempfile.TemporaryDirectory() as tmp:
                    name = Path(q['name'][0].replace('\\', '/')).name
                    path = Path(tmp) / ('upload' + os.path.splitext(name)[1])
                    with open(path, 'wb') as f:
                        left = length
                        while left > 0:
                            chunk = self.rfile.read(min(left, 1 << 20))
                            if not chunk:
                                raise engine.ModError('Upload was cut off.')
                            f.write(chunk)
                            left -= len(chunk)
                    with LOCK:
                        if not manager.valid_game():
                            raise engine.ModError('Game folder is not set.')
                        pick = [int(i) for i in q['pick'][0].split(',') if i] if 'pick' in q else None
                        result = manager.install(name, path, q.get('replace') == ['1'], pick, q.get('native') == ['1'])
            else:
                body = json.loads(self.rfile.read(length) or b'{}')
                if action == 'browse':
                    result = {'path': browse_folder(body.get('title') or "Choose the No Man's Sky folder")}
                elif action.startswith('up-'):
                    result = update_api(action, body)    # network, as below
                elif action.startswith(('nx-', 'pop-')):
                    result = nexus_api(action, body)     # network: never hold the file lock while waiting
                else:
                    with LOCK:
                        result = api(action, body)
            self.send(200, result)
        except engine.ModError as e:
            log_error(action, e)
            self.send(400, {'error': str(e)})
        except PermissionError as e:
            self.send(400, {'error': 'Windows blocked access to %s. Close the game and any Explorer window using it, then try again.' % e.filename})
        except Exception as e:  # report instead of dying silently
            traceback.print_exc()
            log_error(action, repr(e))
            self.send(500, {'error': 'Unexpected error: %s' % e})


def edge():
    for base in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles'), os.environ.get('LocalAppData')):
        exe = Path(base or '') / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
        if base and exe.is_file():
            return str(exe)


BASE_URL = ''
NO_WINDOW = '--no-window' in sys.argv


def open_popup(job_id):
    global last_seen
    last_seen = time.time()
    if NO_WINDOW:
        print('popup %s/popup?job=%s#%s' % (BASE_URL, quote(str(job_id)), TOKEN), flush=True)
        if not os.environ.get('NMSMM_REAL_POPUP'):
            return
    threading.Thread(target=native_popup, args=(str(job_id),), daemon=True).start()


def popup_log(text):
    try:
        path = DATA / 'popup.log'
        if path.is_file() and path.stat().st_size > 200000:
            path.unlink()
        with open(path, 'a', encoding='utf-8') as f:
            f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text.rstrip()))
    except OSError:
        pass


def native_popup(job_id):
    """Run the small window as its own program. If it does not appear, use a browser window instead."""
    exe = Path(sys.executable)
    quiet = exe.with_name('pythonw.exe')
    shown = threading.Event()
    popup_log('job %s: opening window' % job_id)
    try:
        child = subprocess.Popen([str(quiet if quiet.is_file() else exe), '-u', str(HERE / 'popup_win.py'),
                                  BASE_URL, job_id], env=dict(os.environ, NMSMM_TOKEN=TOKEN),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

        def listen():
            for line in child.stdout:
                text = line.decode('utf-8', 'replace')
                popup_log('job %s: %s' % (job_id, text))
                if text.startswith('shown'):
                    shown.set()
        reader = threading.Thread(target=listen, daemon=True)
        reader.start()
        for _ in range(100):
            if shown.wait(0.1) or child.poll() is not None:
                break
        reader.join(0.3)
        if shown.is_set():
            code = child.wait()
            reader.join(1)
            popup_log('job %s: window closed (%s)' % (job_id, code))
            if code == 0:
                return
        else:
            popup_log('job %s: window did not appear (%s)' % (job_id, child.poll()))
            child.kill()
    except OSError as e:
        popup_log('job %s: could not start: %s' % (job_id, e))
    popup_log('job %s: using a browser window instead' % job_id)
    url = '%s/popup?job=%s#%s' % (BASE_URL, quote(job_id), TOKEN)
    if os.name == 'nt' and edge():
        subprocess.Popen([edge(), '--app=' + url, '--window-size=760,540'])
    else:
        webbrowser.open(url)


def collector():
    while True:
        time.sleep(1.5)
        try:
            if manager.valid_game():
                nx.collect()
                for job_id in nx.waiting_windows():
                    open_popup(job_id)
        except Exception:
            traceback.print_exc()


def already_running():
    """If this manager is already running, return its address."""
    run = manager.load_json('running.json', {})
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://127.0.0.1:%d/alive' % int(run['port']), timeout=0.6) as r:
            if json.loads(r.read()).get('version') == VERSION:
                return 'http://127.0.0.1:%d/#%s' % (int(run['port']), run['token'])
    except Exception:
        return None


def open_window(url):
    if os.name == 'nt':
        for base in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles'), os.environ.get('LocalAppData')):
            edge = Path(base or '') / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
            if base and edge.is_file():
                subprocess.Popen([str(edge), '--app=' + url, '--window-size=1500,940'])
                return
    webbrowser.open(url)


def watchdog():
    while True:
        time.sleep(30)
        if time.time() - last_seen > 900:
            with LOCK:
                os._exit(0)


if __name__ == '__main__':
    if '--uninstall' in sys.argv:            # used by the uninstaller: give the download button back
        paths.close_others(include_own=True)
        try:
            nx.set_handler(False)
        except Exception:
            traceback.print_exc()
        sys.exit(0)
    other = already_running()
    if other:
        if not NO_WINDOW:
            open_window(other)
        sys.exit(0)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    url = 'http://127.0.0.1:%d/#%s' % (server.server_address[1], TOKEN)
    print('GA Mod Manager v%s is running. Keep this window open; use "Quit" in the app to close it.' % VERSION)
    print(url, flush=True)
    BASE_URL = 'http://127.0.0.1:%d' % server.server_address[1]
    manager.save_json('running.json', {'port': server.server_address[1], 'token': TOKEN})
    nx.auto.wake.set()
    threading.Thread(target=nx.auto.run, daemon=True).start()
    threading.Thread(target=collector, daemon=True).start()
    try:
        nx.upgrade_handler()
    except Exception:
        traceback.print_exc()
    threading.Thread(target=watchdog, daemon=True).start()
    if '--no-window' not in sys.argv:
        open_window(url)
    server.serve_forever()
