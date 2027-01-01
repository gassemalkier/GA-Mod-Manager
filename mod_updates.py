"""Serialize background updates. Signed Nexus download links only live in memory."""
import tempfile
import threading
import time
from pathlib import Path

from engine import ModError


class ModUpdates:
    def __init__(self, nx, lock):
        self.nx, self.m, self.lock = nx, nx.m, lock
        self.check_lock = threading.Lock()
        self.wake = threading.Event()
        self.links = {}
        self.next_check = 0
        self.verified_game = None
        self.revision = 0
        self.message = ''
        self.results = self.m.load_json('auto-results.json', {})

    def status(self):
        return dict(message=self.message, revision=self.revision, results=dict(self.results))

    def enabled(self):
        return self.nx.options()['autoMods'] and self.m.valid_game()

    def authorize(self, mod, file, key, expires):
        with self.lock:
            if not self.enabled():
                return False
            for mid, u in self.m.load_json('updates.json', {}).items():
                if u.get('eligible') and (int(u['mod']), int(u['file'])) == (int(mod), int(file)):
                    if self.results.get(mid, {}).get('file') == u['file']:
                        return False
                    if self.m.load_json('meta.json', {}).get(mid, {}).get('paused') or any(
                            mid in rec.get('mods', []) for rec in self.m.load_json('native.json', {}).values()):
                        return False
                    self.links[(mid, int(file))] = (key, expires)
                    self.wake.set()
                    return True
        return False

    def check(self):
        with self.check_lock:
            with self.lock:
                self.m.autolink()
                checked_game = self.m.game
                mods = self.m.scan().get('mods', [])
            result = self.nx.check_updates(mods)
            with self.lock:
                if self.m.game != checked_game:
                    self.changed()
                    raise ModError('Game folder changed during the check.')
                self.verified_game = checked_game
                self.results = {mid: row for mid, row in self.results.items()
                                if mid not in result['updates'] and row['message'].startswith('Updated to')}
                self.m.save_json('auto-results.json', self.results)
                self.next_check = time.time() + 21600
                self.revision += 1
                self.wake.set()
            return result

    def restored(self, folder):
        self.results.pop(folder.upper(), None)
        self.m.save_json('auto-results.json', self.results)
        self.revision += 1
        self.wake.set()

    def changed(self):
        self.next_check = 0
        self.verified_game = None
        self.wake.set()

    def run(self):
        while True:
            self.wake.wait(10 if self.message.startswith('Waiting') else 60)
            self.wake.clear()
            try:
                self.tick()
            except Exception as exc:
                self.message = 'Automatic update check failed. ' + str(exc)[:180]
                self.wake.clear()
                self.verified_game = None
                self.next_check = time.time() + 3600

    def tick(self):
        if not self.enabled():
            self.links.clear()
            self.message = ''
            return
        if not self.nx.key():
            self.message = 'Connect your Nexus account to update mods.'
            return
        if time.time() >= self.next_check:
            self.message = 'Checking Nexus for updatesâ€¦'
            self.check()
        with self.check_lock:
            if self.verified_game == self.m.game:
                self.apply_pending()

    def apply_pending(self):
        premium = self.m.load_json('nexus.json', {}).get('premium', False)
        updates = self.m.load_json('updates.json', {})
        self.message = ''
        with self.lock:
            self.links = {token: pair for token, pair in self.links.items()
                          if updates.get(token[0], {}).get('file') == token[1]}
        for mid, u in list(updates.items()):
            if not self.enabled():
                return
            token = (mid, int(u['file']))
            if not u.get('eligible') or (not premium and token not in self.links):
                continue
            if self.results.get(mid, {}).get('file') == u['file'] and token not in self.links:
                continue
            with self.lock:
                if self.m.game != self.verified_game:
                    return
                if self.m.load_json('meta.json', {}).get(mid, {}).get('paused'):
                    self.links.pop(token, None)
                    continue
                if any(mid in rec.get('mods', []) for rec in self.m.load_json('native.json', {}).values()):
                    self.results[mid] = dict(file=u['file'], message='Review manually Â· This mod has a native helper.')
                    self.revision += 1
                    continue
                if self.m.game_running():
                    self.message = 'Waiting for No Manâ€™s Sky to close.'
                    return
                game = self.m.game
                auth = self.links.pop(token, (None, None))
            self.message = 'Updating ' + mid + ' to ' + u['version'] + 'â€¦'
            try:
                self.install(mid, u, game, auth)
            except Exception as exc:
                if self.m.game_running():
                    if auth[0]:
                        self.links[token] = auth
                    self.message = 'Waiting for No Manâ€™s Sky to close.'
                    return
                message = 'Review manually Â· ' + str(exc)[:180]
            else:
                updates.pop(mid)
                self.m.save_json('updates.json', updates)
                message = 'Updated to ' + u['version'] + ' Â· Previous version in Backups'
            with self.lock:
                self.results[mid] = dict(file=u['file'], message=message)
                self.m.save_json('auto-results.json', self.results)
                self.revision += 1
        self.message = ''

    def install(self, mid, u, game, auth):
        job = dict(id=str(time.time_ns()), mod=int(u['mod']), fileId=int(u['file']),
                   name=mid, expected=u['version'], state='downloading', done=0)
        with tempfile.TemporaryDirectory() as folder:
            archive = self.nx._download(job, *auth, destination=Path(folder))
            with self.lock:
                if not self.enabled() or game != self.m.game or not self.nx.key():
                    raise ModError('Automatic updates disabled or game folder changed.')
                mods = [m for m in self.m.scan()['mods'] if str(m['nexus']) == str(u['mod'])]
                if len(mods) != 1 or mods[0]['id'] != mid or mods[0]['ownMod']:
                    raise ModError('The installed variant changed.')
                mod = mods[0]
                if u['had'] != '%s|%s' % (mod['version'], mod['stamp']):
                    raise ModError('Installed version changed. Check again.')
                if any(mid in rec.get('mods', []) for rec in self.m.load_json('native.json', {}).values()):
                    raise ModError('This mod has a native helper.')
                update = dict(u, id=mid, filename=archive.name)
                self.m.install(archive.name, archive, update=update)
