"""Nexus Mods: account link, browsing, downloads and the "Mod Manager Download" button.
Uses the official API with the user's own personal API key. Standard library only."""
import base64
import html
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import engine
import paths
from engine import ModError

APP_NAME, APP_VERSION = 'GA Mod Manager', '1.0.4'
GAME = 'nomanssky'
API = os.environ.get('NEXUS_API', 'https://api.nexusmods.com')
SITE = 'https://www.nexusmods.com/' + GAME
KEY_PAGE = 'https://next.nexusmods.com/settings/api-keys'
TOOLS = re.compile(r'utilit|\btools?\b|save ?(game )?editor|trainer', re.I)
NXM = re.compile(r'^nxm://[A-Za-z0-9_.~/?=&%+\-]+/?$', re.I)
REG = r'Software\Classes\nxm'


# ---------- key storage: encrypted for this Windows user ----------
def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src, out = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        raise ModError('Windows could not protect the Nexus key.')
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


def plain(text):
    text = re.sub(r'<br\s*/?>|\[/?[a-z*]+(=[^\]]*)?\]', ' ', str(text or ''), flags=re.I)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', text))).strip()


def version_newer(remote, local):
    def parts(v):
        v = v.strip().lower().lstrip('v').strip()
        if not re.fullmatch(r'\d+(\.\d+)*', v):
            return None
        n = [int(x) for x in v.split('.')]
        while n and n[-1] == 0:
            n.pop()
        return n
    a, b = parts(remote), parts(local)
    if a is None or b is None:
        return remote.strip().lower().lstrip('v') != local.strip().lower().lstrip('v')
    return a > b


def parse_nxm(url):
    url = url.strip()
    if not NXM.match(url):
        raise ModError('That download link is not valid.')
    u = urllib.parse.urlsplit(url)
    m = re.fullmatch(r'/mods/(\d+)/files/(\d+)/?', u.path)
    q = dict(urllib.parse.parse_qsl(u.query))
    if u.netloc.lower() != GAME or not m:
        raise ModError('That download link is not for a No Man\'s Sky mod.')
    if not q.get('key') or not q.get('expires'):
        raise ModError('That download link is incomplete. Press "Mod Manager Download" on the Nexus page again.')
    return int(m.group(1)), int(m.group(2)), q['key'], q['expires']


class Nexus:
    def __init__(self, manager):
        self.m = manager
        self.jobs = manager.load_json('jobs.json', [])
        for j in self.jobs:
            if j['state'] == 'downloading':
                j.update(state='failed', error='The manager was closed during this download.')
        self.lock = threading.Lock()
        self.auto = None
        self.links = {}          # job id -> one-time key from the website, kept in memory only
        self.stop = set()
        self.sizes = {}
        self.cache = {}
        self.problems = []
        for j in self.jobs:
            for k, v in (('popup', False), ('shown', True), ('installed', ''), ('category', ''), ('note', '')):
                j.setdefault(k, v)
            j['shown'] = True
            if j['state'] == 'asking':     # the one-time website key lived only in memory
                j.update(state='failed', error='The manager was closed before this started. '
                         'Press "Mod Manager Download" on the web page again.')

    # ---------- requests ----------
    def key(self):
        try:
            raw = base64.b64decode((self.m.data / 'nexus.key').read_bytes())
        except (OSError, ValueError):
            return None
        return (_dpapi(raw, False) if os.name == 'nt' else raw).decode('utf-8')

    def request(self, path, body=None, key=None, method=None, form=None):
        key = key or self.key()
        headers = {'Application-Name': APP_NAME, 'Application-Version': APP_VERSION,
                   'User-Agent': 'GAModManager/' + APP_VERSION, 'Accept': 'application/json'}
        if key:
            headers['apikey'] = key
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        if form is not None:
            data = urllib.parse.urlencode(form).encode('ascii')
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        try:
            with urllib.request.urlopen(urllib.request.Request(API + path, data, headers, method=method), timeout=25) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                said = json.loads(e.read()).get('message', '')
            except Exception:
                said = ''
            reasons = {'NOT_DOWNLOADED_MOD': 'Nexus only lets you endorse a mod you downloaded with this account.',
                       'TOO_SOON_AFTER_DOWNLOAD': 'Wait 15 minutes after downloading before you endorse.',
                       'IS_OWN_MOD': 'You cannot endorse your own mod.'}
            if said in reasons:
                raise ModError(reasons[said])
            if e.code == 401:
                raise ModError('Nexus did not accept your key. Connect your account again.')
            if e.code == 429:
                raise ModError('Nexus says there were too many requests. Wait an hour and try again.')
            raise ModError('Nexus answered with an error (%d). %s' % (e.code, plain(said)[:200]))
        except (urllib.error.URLError, TimeoutError, OSError):
            raise ModError('Could not reach Nexus Mods. Check your internet connection.')
        except ValueError:
            raise ModError('Nexus sent an answer I could not read.')

    def need_key(self):
        if not self.key():
            raise ModError('Connect your Nexus account first.')

    # ---------- account ----------
    def connect(self, key):
        key = ''.join(key.split())
        if not 20 <= len(key) <= 2000 or not key.isascii():
            raise ModError('That does not look like an API key. Copy the whole "Personal API Key".')
        who = self.request('/v1/users/validate.json', key=key)
        raw = key.encode('utf-8')
        (self.m.data / 'nexus.key').write_bytes(base64.b64encode(_dpapi(raw, True) if os.name == 'nt' else raw))
        self.m.save_json('nexus.json', {'name': str(who.get('name', '')), 'premium': bool(who.get('is_premium'))})

    def disconnect(self):
        for f in ('nexus.key', 'nexus.json'):
            try:
                (self.m.data / f).unlink()
            except FileNotFoundError:
                pass

    def status(self):
        info = self.m.load_json('nexus.json', {})
        return {'connected': bool(self.key()), 'name': info.get('name', ''), 'premium': info.get('premium', False),
                'handler': self.handler_state(), 'updates': self.m.load_json('updates.json', {}),
                'checked': self.m.load_json('checked.json', {}).get('time', 0),
                'lastLink': self.m.load_json('lastlink.json', {}).get('time', 0), 'social': self.social(),
                'autolaunch': self.autolaunch_state()}

    # ---------- what a mod says it needs ----------
    def requirements(self, mods, helpers, refresh=False):
        """Requirements listed on the Nexus pages of the installed mods, and which of them are missing."""
        saved = self.m.load_json('requirements.json', {})
        linked = sorted({int(m['nexus']) for m in mods if m['nexus']})
        if refresh and self.key():
            found = {}
            for i in range(0, len(linked), 20):
                nodes = self._ask_requirements(linked[i:i + 20])
                for n in nodes:
                    reqs = ((n.get('modRequirements') or {}).get('nexusRequirements') or {}).get('nodes') or []
                    found[str(n.get('modId'))] = [
                        {'mod': str(r.get('modId') or ''), 'name': plain(r.get('modName')),
                         'external': bool(r.get('externalRequirement')), 'url': str(r.get('url') or ''),
                         'notes': plain(r.get('notes'))[:200]} for r in reqs]
            saved = {'time': time.time(), 'mods': found}
            self.m.save_json('requirements.json', saved)
        have = {str(m['nexus']) for m in mods if m['nexus']}
        have |= {h['nexus'] for h in helpers if h['installed'] and h['nexus']}
        need = {}
        for m in mods:
            for r in saved.get('mods', {}).get(str(m['nexus']), []) if m['nexus'] else []:
                key = r['url'] or r['name'] if r['external'] else r['mod']
                entry = need.setdefault(key, dict(r, state='outside' if r['external'] else
                                                  'installed' if r['mod'] in have else 'missing', usedBy=[]))
                entry['usedBy'].append(m['id'])
        for entry in need.values():
            if not entry['url'].startswith('https://'):
                entry['url'] = ''
        return {'time': saved.get('time', 0), 'list': sorted(need.values(), key=lambda e: (e['state'] != 'missing', e['name']))}

    def _ask_requirements(self, ids):
        variables = {'ids': [{'gameDomain': GAME, 'modId': i} for i in ids]}
        for fields in ('modId modName externalRequirement url notes', 'modId modName externalRequirement'):
            query = ('query($ids: [CompositeDomainWithIdInput!]!) { legacyModsByDomain(ids: $ids) '
                     '{ nodes { modId modRequirements { nexusRequirements { nodes { %s } } } } } }' % fields)
            r = self.request('/v2/graphql', {'query': query, 'variables': variables})
            if not r.get('errors') and r.get('data'):
                return r['data']['legacyModsByDomain']['nodes']
        raise ModError('Nexus did not give the requirement lists. Check the mod pages on the website instead.')

    # ---------- endorse and track ----------
    def social(self, refresh=False):
        if refresh and self.key():
            ends = self.request('/v1/user/endorsements.json')
            tracked = self.request('/v1/user/tracked_mods.json')
            self.m.save_json('social.json', {
                'endorsed': [str(e['mod_id']) for e in ends if e.get('domain_name') == GAME
                             and str(e.get('status', e.get('endorse_status'))) == 'Endorsed'],
                'tracked': [str(t['mod_id']) for t in tracked if t.get('domain_name') == GAME]})
        d = self.m.load_json('social.json', {})
        return {'endorsed': d.get('endorsed', []), 'tracked': d.get('tracked', [])}

    def _remember(self, kind, mod_id, on):
        d = self.social()
        ids = [i for i in d[kind] if i != str(mod_id)] + ([str(mod_id)] if on else [])
        d[kind] = ids
        self.m.save_json('social.json', d)
        self.cache.pop(int(mod_id), None)
        return d

    def endorse(self, mod_id, on, version=''):
        self.need_key()
        mod_id = int(mod_id)
        if not version:
            version = str(self.request('/v1/games/%s/mods/%d.json' % (GAME, mod_id)).get('version') or '')
        self.request('/v1/games/%s/mods/%d/%s.json' % (GAME, mod_id, 'endorse' if on else 'abstain'),
                     {'version': version}, method='POST')
        return self._remember('endorsed', mod_id, on)

    def track(self, mod_id, on):
        self.need_key()
        mod_id = int(mod_id)
        self.request('/v1/user/tracked_mods.json?domain_name=' + GAME, method='POST' if on else 'DELETE',
                     form={'mod_id': mod_id})
        return self._remember('tracked', mod_id, on)

    # ---------- browsing ----------
    @staticmethod
    def card(d):
        pic = d.get('picture_url') or d.get('thumbnailUrl') or d.get('pictureUrl') or ''
        return {'id': d.get('mod_id') or d.get('modId'), 'name': plain(d.get('name')),
                'summary': plain(d.get('summary'))[:300], 'version': str(d.get('version') or ''),
                'author': plain(d.get('author') or d.get('uploaded_by')),
                'likes': d.get('endorsement_count', d.get('endorsements')),
                'picture': pic if str(pic).startswith('https://') else '',
                'updated': d.get('updated_timestamp') or d.get('updatedAt') or '',
                'added': d.get('created_timestamp') or d.get('createdAt') or ''}

    @staticmethod
    def visible(d):
        return bool(d.get('name')) and d.get('available', True) is not False \
            and not d.get('contains_adult_content') and not d.get('adultContent')

    def categories(self):
        if 'cats' not in self.cache:
            try:
                game = self.request('/v1/games/%s.json' % GAME)
                self.cache['cats'] = {c['category_id']: c['name'] for c in game.get('categories', [])}
            except ModError:
                return {}
        return self.cache['cats']

    def is_mod(self, d, cats):
        kind = cats.get(d.get('category_id'), '') or (d.get('modCategory') or {}).get('name', '')
        return self.visible(d) and not TOOLS.search(kind) and not TOOLS.search(str(d.get('name')))

    def browse(self, kind):
        self.need_key()
        if kind not in ('trending', 'latest_added', 'latest_updated'):
            raise ModError('Unknown list.')
        cats = self.categories()
        if kind != 'trending':
            # the search service can give a longer list than the 10 of the simple one
            field = 'createdAt' if kind == 'latest_added' else 'updatedAt'
            flt = {'gameDomainName': [{'value': GAME, 'op': 'EQUALS'}]}
            full = 'modId name summary version author endorsements pictureUrl createdAt updatedAt adultContent'
            for fields in (full + ' modCategory { name }', full):
                query = ('query($f: ModsFilter, $s: [ModsSort!]) { mods(filter: $f, sort: $s, count: 40) '
                         '{ nodes { %s } } }' % fields)
                try:
                    r = self.request('/v2/graphql', {'query': query,
                                                     'variables': {'f': flt, 's': [{field: {'direction': 'DESC'}}]}})
                except ModError:
                    break
                if not r.get('errors') and r.get('data'):
                    return {'mods': [self.card(d) for d in r['data']['mods']['nodes'] if self.is_mod(d, cats)]}
        found = self.request('/v1/games/%s/mods/%s.json' % (GAME, kind))
        found.sort(key=lambda d: -(d.get('created_timestamp' if kind == 'latest_added' else 'updated_timestamp') or 0))
        return {'mods': [self.card(d) for d in found if self.is_mod(d, cats)]}

    def search(self, text):
        text = text.strip()[:80]
        if len(text) < 2:
            raise ModError('Type at least two letters.')
        flt = {'gameDomainName': [{'value': GAME, 'op': 'EQUALS'}], 'name': [{'value': text, 'op': 'WILDCARD'}]}
        full = 'modId name summary version author endorsements pictureUrl updatedAt adultContent'
        for fields in (full, 'modId name summary endorsements pictureUrl'):
            query = 'query($f: ModsFilter) { mods(filter: $f, count: 30) { nodes { %s } } }' % fields
            r = self.request('/v2/graphql', {'query': query, 'variables': {'f': flt}})
            if not r.get('errors') and r.get('data'):
                nodes = [d for d in r['data']['mods']['nodes'] if self.visible(d)]
                nodes.sort(key=lambda d: -(d.get('endorsements') or 0))
                return {'mods': [self.card(d) for d in nodes]}
        raise ModError('Nexus search did not work. Use the "Website" button instead.')

    def mod(self, mod_id):
        self.need_key()
        mod_id = int(mod_id)
        kept = self.cache.get(mod_id)
        if kept and time.time() - kept[0] < 600:
            return kept[1]
        d = self.request('/v1/games/%s/mods/%d.json' % (GAME, mod_id))
        out = [{'id': f['file_id'], 'name': plain(f.get('name')), 'version': str(f.get('version') or ''),
                'group': f.get('category_name'), 'size': (f.get('size_kb') or f.get('size') or 0) * 1024,
                'time': f.get('uploaded_timestamp') or 0, 'about': plain(f.get('description'))[:300]}
               for f in self.files(mod_id)]
        order = ['MAIN', 'UPDATE', 'OPTIONAL', 'MISCELLANEOUS']
        out.sort(key=lambda f: (order.index(f['group']), -f['time']))
        result = {'mod': self.card(d), 'files': out}
        self.cache[mod_id] = (time.time(), result)
        return result

    def pictures(self, ids):
        """Picture, author and one line of text for some mods, remembered on disk so Nexus is asked once."""
        self.need_key()
        saved = self.m.load_json('pictures.json', {})
        need = [i for i in dict.fromkeys(str(int(i)) for i in ids) if i not in saved][:25]
        for i in need:
            try:
                d = self.request('/v1/games/%s/mods/%s.json' % (GAME, i))
            except ModError:
                break                       # try again next time
            pic = str(d.get('picture_url') or '')
            saved[i] = {'picture': pic if pic.startswith('https://') else '', 'author': plain(d.get('author')),
                        'summary': plain(d.get('summary'))[:170]}
        if need:
            self.m.save_json('pictures.json', saved)
        return {i: saved[i] for i in (str(int(x)) for x in ids) if i in saved}

    def files(self, mod_id):
        found = self.request('/v1/games/%s/mods/%d/files.json' % (GAME, mod_id)).get('files', [])
        return [f for f in found if f.get('category_name') in ('MAIN', 'UPDATE', 'OPTIONAL', 'MISCELLANEOUS')]

    @staticmethod
    def newer_file(m, files, alone):
        """The newer file that replaces an installed mod, or None."""
        base = m.get('base') or engine.squash(m['folder'])
        same = [f for f in files if base in (engine.squash(str(f.get('name'))),
                                             engine.squash(engine.parse_download(os.path.splitext(str(f.get('file_name')))[0])['name']))]
        if not same and alone:
            main = [f for f in files if f.get('category_name') == 'MAIN']
            same = main if len(main) == 1 else []
        if not same:
            return None
        top = max(same, key=lambda f: f.get('uploaded_timestamp') or 0)
        version = str(top.get('version') or '')
        if m.get('stamp'):
            newer = (top.get('uploaded_timestamp') or 0) > m['stamp'] + 120
        else:
            newer = bool(version and m['version']) and version_newer(version, m['version'])
        return top if newer else None

    def check_updates(self, mods):
        self.need_key()
        found, cache, failed = {}, {}, 0
        linked = [m for m in mods if m['nexus']]
        for m in linked:
            n = m['nexus']
            if n not in cache:
                try:
                    cache[n] = self.files(int(n))
                except ModError as e:
                    if 'error (' not in str(e):
                        raise
                    cache[n] = []
                    failed += 1
            top = self.newer_file(m, cache[n], sum(x['nexus'] == n for x in linked) == 1)
            if top:
                base = m.get('base') or engine.squash(m['folder'])
                mains = [f for f in cache[n] if f.get('category_name') == 'MAIN']
                matching = [f for f in mains if base and base in (
                    engine.squash(str(f.get('name') or '')),
                    engine.squash(engine.parse_download(Path(f.get('file_name') or '').stem)['name']))]
                numeric = all(re.fullmatch(r'[vV]?\d+(?:\.\d+)*', str(v or ''))
                              for v in (top.get('version'), m['version']))
                eligible = (matching == [top] and numeric and version_newer(str(top['version']), m['version'])
                            and sum(x['nexus'] == n for x in linked) == 1 and not m.get('ownMod'))
                found[m['id']] = {'version': str(top.get('version') or '?'), 'had': '%s|%s' % (m['version'], m.get('stamp', 0)),
                                  'eligible': bool(eligible), 'stamp': top.get('uploaded_timestamp') or 0,
                                  'mod': n, 'file': top['file_id'], 'name': plain(top.get('name'))}
        self.m.save_json('updates.json', found)
        self.m.save_json('checked.json', {'time': time.time()})
        return {'updates': found, 'checked': len(linked), 'unlinked': len(mods) - len(linked), 'failed': failed}

    # ---------- downloads ----------
    def start(self, mod_id, file_id, key=None, expires=None):
        self.need_key()
        mod_id, file_id = int(mod_id), int(file_id)
        with self.lock:
            if any(j['mod'] == mod_id and j['fileId'] == file_id and j['state'] == 'downloading' for j in self.jobs):
                return {}
            job = self.new_job(source='nexus', mod=mod_id, fileId=file_id, name='Mod %d' % mod_id, state='downloading')
            self.links[job['id']] = (key, expires)
        threading.Thread(target=self._download, args=(job, key, expires), daemon=True).start()
        return {'job': job['id']}

    def new_job(self, **values):
        job = {'id': str(time.time_ns()), 'mod': 0, 'fileId': 0, 'name': '', 'file': '', 'version': '', 'picture': '',
               'state': 'ready', 'done': 0, 'total': 0, 'speed': 0, 'error': '', 'handled': False, 'time': time.time(),
               'popup': False, 'shown': False, 'installed': '', 'category': '', 'note': '', 'source': 'nexus'}
        job.update(values)
        self.jobs.append(job)
        if len(self.jobs) > 60:
            keep = [j for j in self.jobs[:-60] if j['state'] in ('downloading', 'asking')]
            self.jobs[:] = keep + self.jobs[-60:]
        return job

    def job(self, job_id):
        return next((j for j in self.jobs if j['id'] == job_id), None)

    def ask(self, mod_id, file_id, key, expires):
        """A link caught from the website: show the small window first, download when the user says so."""
        if self.auto and self.auto.authorize(mod_id, file_id, key, expires):
            return {}
        with self.lock:
            old = next((j for j in self.jobs if j['mod'] == mod_id and j['fileId'] == file_id
                        and j['state'] in ('asking', 'downloading')), None)
            job = old or self.new_job(mod=mod_id, fileId=file_id, name='Mod %d' % mod_id, state='asking', popup=True)
            self.links[job['id']] = (key, expires)
            job['shown'] = False
        self.save_jobs()
        if not self.options()['popup']:          # no small window: download straight away
            job['popup'] = False
            try:
                self.begin(job['id'])
            except ModError as e:
                job.update(state='failed', error=str(e))
            return job
        threading.Thread(target=self._describe, args=(job,), daemon=True).start()
        return job

    def _describe(self, job):
        try:
            base = '/v1/games/%s/mods/%d' % (GAME, job['mod'])
            info = self.request(base + '.json')
            f = self.request('%s/files/%d.json' % (base, job['fileId']))
            pic = str(info.get('picture_url') or '')
            job.update(name=plain(info.get('name')) or job['name'], file=str(f.get('file_name') or ''),
                       version=str(f.get('version') or ''), picture=pic if pic.startswith('https://') else '',
                       total=f.get('size_in_bytes') or (f.get('size_kb') or 0) * 1024)
        except (ModError, ValueError, TypeError):
            pass

    def begin(self, job_id):
        j = self.job(job_id)
        if not j or j['state'] not in ('asking', 'failed') or not j['mod']:
            return
        self.need_key()
        key, expires = self.links.get(job_id, (None, None))
        j.update(state='downloading', done=0, error='')
        threading.Thread(target=self._download, args=(j, key, expires), daemon=True).start()

    def save_jobs(self):
        with self.lock:
            self.m.save_json('jobs.json', self.jobs)

    def cancel(self, job_id):
        self.stop.add(job_id)

    def retry(self, job_id):
        j = next((j for j in self.jobs if j['id'] == job_id and j['state'] == 'failed' and j['mod']), None)
        if not j:
            return {}
        key, expires = self.links.get(job_id, (None, None))
        self.dismiss(job_id)
        return self.start(j['mod'], j['fileId'], key, expires)

    def _download(self, job, key, expires, destination=None):
        part = None
        try:
            base = '/v1/games/%s/mods/%d' % (GAME, job['mod'])
            info = self.request(base + '.json')
            f = self.request('%s/files/%d.json' % (base, job['fileId']))
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(f.get('file_name') or '')).strip(' .')
            if os.path.splitext(name)[1].lower() not in ('.zip', '.7z', '.rar'):
                raise ModError('This file is not a .zip, .7z or .rar, so it cannot be installed.')
            pic = str(info.get('picture_url') or '')
            job.update(name=plain(info.get('name')) or job['name'], file=name, version=str(f.get('version') or ''),
                       picture=pic if pic.startswith('https://') else '',
                       total=(f.get('size_in_bytes') or (f.get('size_kb') or 0) * 1024))
            link = '%s/files/%d/download_link.json' % (base, job['fileId'])
            if key:
                link += '?' + urllib.parse.urlencode({'key': key, 'expires': expires})
            urls = self.request(link)
            if not urls:
                raise ModError('Nexus gave no download address.')
            url = urllib.parse.quote(urls[0]['URI'], safe=":/?&=%+,;-_.~!$'()*@#")
            if not url.startswith('https://') and not (url.startswith('http://127.0.0.1') and 'NEXUS_API' in os.environ):
                raise ModError('Nexus gave an unsafe download address.')
            folder = destination or self.m.downloads_dir()
            folder.mkdir(parents=True, exist_ok=True)
            part = folder / (name + '.part')
            req = urllib.request.Request(url, headers={'User-Agent': 'GAModManager/' + APP_VERSION})   # no key here
            with urllib.request.urlopen(req, timeout=60) as r, open(part, 'wb') as out:
                length = int(r.headers.get('Content-Length') or 0)
                job['total'] = length or job['total']
                began = time.time()
                while True:
                    if job['id'] in self.stop:
                        raise ModError('Cancelled.')
                    chunk = r.read(1 << 18)
                    if not chunk:
                        break
                    out.write(chunk)
                    job['done'] += len(chunk)
                    job['speed'] = job['done'] / max(time.time() - began, 0.2)
                    if job['done'] > 4 * 1024 ** 3:
                        raise ModError('The file is too large.')
            if length and job['done'] != length:
                raise ModError('The download was cut off. Try again.')
            if destination is not None:
                if not job['done'] or (f.get('size_in_bytes') and job['done'] != int(f['size_in_bytes'])):
                    raise ModError('Incomplete update download.')
                if str(f.get('version')) != job['expected'] or f.get('category_name') != 'MAIN':
                    raise ModError('The Nexus file changed. Check for updates again.')
                os.replace(part, folder / name)
                return folder / name
            os.replace(part, folder / name)
            records = self.m.load_json('nexus_files.json', {})
            records[name] = {'name': plain(f.get('name')) or job['name'], 'nexus': str(job['mod']),
                             'version': str(f.get('version') or info.get('version') or ''),
                             'stamp': f.get('uploaded_timestamp') or 0}
            self.m.save_json('nexus_files.json', records)
            job.update(state='ready', finished=time.time())
        except ModError as e:
            if destination is not None:
                raise
            job.update(state='failed', error=str(e))
        except Exception as e:
            if destination is not None:
                raise ModError('Download failed. Try again.') from e
            job.update(state='failed', error='Download failed: %s' % e)
        finally:
            if part and part.exists() and job['state'] != 'ready':
                try:
                    part.unlink()
                except OSError:
                    pass
            self.stop.discard(job['id'])
            if destination is None:
                self.save_jobs()

    def options(self):
        saved = self.m.load_json('config.json', {}).get('options', {})
        quiet = {'autoMods': False, 'popup': False, 'autoinstall': False}     # downloads arrive quietly and wait for you
        return {k: bool(saved.get(k, quiet.get(k, True))) for k in
                ('autoMods', 'watch', 'popup', 'autoinstall', 'ontop', 'autoupdate', 'selfupdate')}

    def set_option(self, name, value):
        if name not in self.options():
            raise ModError('Unknown setting.')
        config = self.m.load_json('config.json', {})
        config.setdefault('options', {})[name] = bool(value)
        self.m.save_json('config.json', config)
        if name == 'watch' and value:
            try:
                (self.m.data / 'watch.json').unlink()      # start fresh: old downloads are not "new"
            except OSError:
                pass
        return self.options()

    def collect(self):
        """Pick up links sent by the "Mod Manager Download" button and new files. Run by the server itself."""
        inbox = self.m.data / 'inbox'
        if inbox.is_dir():
            for p in sorted(inbox.glob('*.txt')):
                try:
                    text = p.read_text(encoding='utf-8')
                    p.unlink()
                    if text.strip().rstrip('/') == 'nxm://%s/test' % GAME:
                        self.test_window()
                    else:
                        self.ask(*parse_nxm(text))
                except (ModError, OSError) as e:
                    self.problems.append(str(e))
        if self.options()['watch']:
            self.watch()

    def prune(self):
        """Drop finished downloads whose file is gone, so the Downloads badge never counts ghosts."""
        gone = [j['id'] for j in self.jobs if j['state'] == 'ready' and j['source'] != 'test' and j['file']
                and not j['handled'] and not (self.m.downloads_dir() / j['file']).is_file()]
        if gone:
            with self.lock:
                self.jobs[:] = [j for j in self.jobs if j['id'] not in gone]
            self.save_jobs()

    def forget_file(self, name, installed=False):
        """A file was installed or deleted from the Downloads list: settle the matching rows."""
        changed = False
        for j in list(self.jobs):
            if j['file'] == name and j['state'] == 'ready':
                if installed:
                    j['handled'] = True
                else:
                    self.jobs.remove(j)
                changed = True
        if changed:
            self.save_jobs()

    def poll(self):
        self.prune()
        problems, self.problems = self.problems, []
        return {'jobs': [dict(j) for j in self.jobs[-30:]], 'problems': problems}

    def test_window(self):
        """A pretend download, to check that the small window appears."""
        with self.lock:
            self.jobs[:] = [j for j in self.jobs if j['source'] != 'test']
        job = self.new_job(source='test', name='Test, nothing is downloaded', popup=True, handled=True)
        return job

    def waiting_windows(self):
        """Jobs whose small window has not been opened yet."""
        out = []
        for j in self.jobs:
            if j['popup'] and not j['shown']:
                j['shown'] = True
                out.append(j['id'])
        return out

    # ---------- anything new that lands in Downloads, however it was downloaded ----------
    @staticmethod
    def for_this_game(path):
        names = engine.zip_names(path) if path.suffix.lower() == '.zip' else engine.seven_names(path)
        if names is None:
            return path.suffix.lower() != '.zip'
        for n in names:
            low = n.lower()
            if low.endswith(('.exml', '.mbin', 'mod.toml')):
                return True
            if any(p in ('globals', 'metadata', 'pipelines') for p in low.split('/')[:-1]):
                return True
        return bool(engine.mod_folders(names)) and not any(n.lower().endswith(('.esp', '.esm', '.esl')) for n in names)

    def _ours(self, rel):
        """Is this file already in the list (so it is not a new download)?"""
        return any(j['file'] == rel for j in self.jobs)

    def _installed_files(self):
        """Names of archives whose mod is already installed."""
        meta = self.m.installed_meta()
        used = {m.get('source') for m in meta}
        have = {(m.get('nexus'), m.get('base')) for m in meta if m.get('nexus')}
        return used, have

    def watch(self):
        """Notice new mod archives. Files that were there before, or are already installed, are never 'new'."""
        config = self.m.load_json('watch.json', {})
        now = time.time()
        archives = self.m.archives()
        mark = lambda rel, st: '%s|%d' % (rel, st.st_size)
        if config.get('format') != 3:
            # first start with this format: everything in the folder now is old
            config = {'format': 3, 'since': now, 'seen': [mark(r, st) for r, p, st in archives]}
            self.m.save_json('watch.json', config)
            return
        seen, changed, added = list(config['seen']), False, 0
        known = set(seen)
        used, have = self._installed_files()
        for rel, p, st in archives:
            key = mark(rel, st)
            if key in known or not st.st_size:
                continue
            when = max(st.st_mtime, st.st_ctime)     # some download tools keep the website's old file date
            if when < config['since'] - 5 or self._ours(rel):
                known.add(key); seen.append(key); changed = True
                continue
            if self.sizes.get(rel) != st.st_size:
                self.sizes[rel] = st.st_size       # wait until it stops growing
                continue
            info = self.m.file_info(p.name)
            state = engine.archive_state(p, st)
            if state == 'writing':
                continue                           # still being written
            known.add(key); seen.append(key); changed = True
            if state == 'broken':
                continue                           # unreadable for 10 minutes: not offered as a new download
            installed = p.name in used or (info['nexus'], engine.squash(info['name'])) in have
            if installed or not info['nexus'] or added >= 10 or not self.for_this_game(p):
                continue
            added += 1
            with self.lock:
                small = self.options()['popup']
                self.new_job(source='folder', mod=int(info['nexus']), name=info['name'], file=rel, popup=small,
                             handled=False, version=info['version'], done=st.st_size, total=st.st_size,
                             finished=now)
            self.save_jobs()
        if changed:
            config['seen'] = seen[-3000:]
            self.m.save_json('watch.json', config)

    def handled(self, job_id):
        for j in self.jobs:
            if j['id'] == job_id:
                j['handled'] = True
        self.save_jobs()

    def delete_file(self, job_id):
        j = self.job(job_id)
        if j and j['file'] and j['state'] != 'downloading':
            try:
                self.m.delete_download(j['file'])
            except ModError:
                pass                       # already gone
        self.dismiss(job_id)

    def dismiss(self, job_id):
        with self.lock:
            self.jobs = [j for j in self.jobs if j['id'] != job_id or j['state'] == 'downloading']
        self.save_jobs()

    # ---------- "Mod Manager Download" button (nxm:// links) ----------
    def command(self):
        launcher = paths.HERE.parent / 'GA Mod Manager.exe'
        if paths.INSTALLED and launcher.is_file():
            return '"%s" "%%1"' % launcher           # browsers then ask to open "GA Mod Manager"
        exe = Path(sys.executable)
        quiet = exe.with_name('pythonw.exe')
        return '"%s" "%s" "%%1"' % (quiet if quiet.is_file() else exe, Path(__file__).resolve().with_name('nxm.py'))

    @staticmethod
    def _read(root, path, name=''):
        import winreg
        try:
            with winreg.OpenKey(root, path) as k:
                return winreg.QueryValueEx(k, name)[0]
        except OSError:
            return None

    def upgrade_handler(self):
        """If an older version of this manager had the button, move it to this one."""
        if os.name != 'nt':
            return
        import winreg
        now = self._read(winreg.HKEY_CLASSES_ROOT, r'nxm\shell\open\command')
        if now and now.lower() != self.command().lower() and re.search(r'ModManager_v\d+[\\/]nxm\.py', now, re.I):
            self.set_handler(True)

    # Chrome-based browsers all read the same rule from their own policy key
    BROWSERS = (r'Software\Policies\Microsoft\Edge', r'Software\Policies\Google\Chrome',
                r'Software\Policies\BraveSoftware\Brave', r'Software\Policies\Vivaldi', r'Software\Policies\Chromium')

    def autolaunch_state(self):
        if os.name != 'nt':
            return False
        import winreg
        return all(self._read(winreg.HKEY_CURRENT_USER, b + r'\AutoLaunchProtocolsFromOrigins', '1') for b in self.BROWSERS)

    def set_autolaunch(self, on):
        """Chrome-based browsers (Edge, Chrome, Brave, Vivaldi, Chromium): let nexusmods.com open nxm links
        without asking each time. This Windows user only. Firefox-based browsers have no such setting."""
        if os.name != 'nt':
            raise ModError('This only works on Windows.')
        import winreg
        rule = json.dumps([{'allowed_origins': ['https://www.nexusmods.com', 'https://next.nexusmods.com'], 'protocol': 'nxm'}])
        for b in self.BROWSERS:
            path = b + r'\AutoLaunchProtocolsFromOrigins'
            if on:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as k:
                    winreg.SetValueEx(k, '1', 0, winreg.REG_SZ, rule)
            else:
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
                except OSError:
                    pass

    def test_link(self):
        """Open a page in the normal web browser with a harmless test link."""
        try:
            (self.m.data / 'test.ok').unlink()
        except FileNotFoundError:
            pass
        page = self.m.data / 'link-test.html'
        page.write_text('<!doctype html><meta charset="utf-8"><title>Test</title><body style="font:18px sans-serif;padding:40px">'
                        '<p>Press the link. If your browser asks which program to use, choose <b>GA Mod Manager</b> (or <b>Python</b> in a plain-folder copy), '
                        'not another mod manager.</p><p><a style="font-size:26px" href="nxm://nomanssky/test">'
                        'Test the Mod Manager Download button</a></p>', encoding='utf-8')
        return page

    def test_result(self):
        return {'ok': (self.m.data / 'test.ok').is_file()}

    def handler_state(self):
        if os.name != 'nt' and 'winreg' not in sys.modules:
            return 'unsupported'
        import winreg
        now = self._read(winreg.HKEY_CLASSES_ROOT, r'nxm\shell\open\command')
        if now and now.lower() == self.command().lower():
            return 'on'
        return 'other' if now else 'off'

    def set_handler(self, on):
        if self.handler_state() == 'unsupported':
            raise ModError('This only works on Windows.')
        import winreg
        user, cmdkey = winreg.HKEY_CURRENT_USER, REG + r'\shell\open\command'
        mine = self.command()
        config = self.m.load_json('config.json', {})
        if on:
            now = self._read(winreg.HKEY_CLASSES_ROOT, r'nxm\shell\open\command')
            ours = now and (now.lower() == mine.lower() or re.search(r'ModManager[^\\/"]*[\\/]nxm\.py|GA Mod Manager\.exe', now, re.I))
            if not ours:
                # remember who had the links before (e.g. Mod Organizer 2 for Skyrim)
                config['nxm_prev'] = {'command': now, 'user': self._read(user, cmdkey)}
                self.m.save_json('config.json', config)
            for path, name, value in ((REG, '', 'URL:NXM Protocol'), (REG, 'URL Protocol', ''), (cmdkey, '', mine)):
                with winreg.CreateKey(user, path) as k:
                    winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        else:
            current = self._read(user, cmdkey)
            if not current or current.lower() != mine.lower():
                return
            before = (config.get('nxm_prev') or {}).get('user')
            if before:
                with winreg.CreateKey(user, cmdkey) as k:
                    winreg.SetValueEx(k, '', 0, winreg.REG_SZ, before)
            else:
                for path in (cmdkey, REG + r'\shell\open', REG + r'\shell', REG):
                    try:
                        winreg.DeleteKey(user, path)
                    except OSError:
                        pass
