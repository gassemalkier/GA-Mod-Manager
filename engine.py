"""GA Mod Manager - engine: scanning, conflict analysis, load order, install/remove."""
import hashlib
import calendar
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import helpers

DOC_EXT = {'.txt', '.md', '.lua', '.toml', '.json', '.png', '.jpg', '.jpeg', '.pdf', '.url', '.ini', '.log', '.html', '.hidden'}
PROGRAMS = ('.exe', '.dll', '.asi', '.bat', '.cmd', '.ps1', '.vbs', '.scr', '.msi')
GAME_DIRS = {'AUDIO', 'FONTS', 'GLOBALS', 'LANGUAGE', 'MATERIALS', 'METADATA', 'MODELS', 'MUSIC', 'PIPELINES',
             'SCENES', 'SHADERS', 'TEXTURES', 'UI', 'VIDEOS'}
ENTRY = '<Property name="Data" value="GcModSettingsInfo"'
KEY_CAP = 300


class ModError(Exception):
    pass


def read_text(path):
    return Path(path).read_bytes().decode('utf-8-sig', errors='replace')


def xml_value(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


def xml_unvalue(s):
    return s.replace('&lt;', '<').replace('&gt;', '>').replace('&quot;', '"').replace('&apos;', "'").replace('&amp;', '&')


def exml_leaves(path):
    """Every value an EXML patch sets, as {readable property path: value}."""
    # The game is more forgiving than a strict XML reader: many mods have "--" inside comments, so drop comments first.
    text = re.sub(r'<!--.*?-->', '', read_text(path), flags=re.S)
    root = ET.fromstring(re.sub(r'^\s*<\?xml[^>]*\?>', '', text).strip())
    out = {}

    def walk(el, prefix):
        kids = [c for c in el if c.tag == 'Property']
        total, seen = {}, {}
        for c in kids:
            total[c.get('name')] = total.get(c.get('name'), 0) + 1
        for c in kids:
            name = c.get('name') or '?'
            if c.get('_id') is not None:
                name += '[%s]' % c.get('_id')
            elif c.get('_index') is not None:
                name += '[%s]' % c.get('_index')
            elif total.get(c.get('name'), 0) > 1:
                seen[name] = seen.get(name, 0) + 1
                name += '(%d)' % seen[name]
            p = prefix + name
            if any(g.tag == 'Property' for g in c):
                walk(c, p + ' > ')
            else:
                out[p] = c.get('value', '')

    walk(root, '')
    return out


def same_value(a, b):
    if a == b:
        return True
    try:
        return abs(float(a) - float(b)) < 1e-6
    except ValueError:
        return a.strip().lower() == b.strip().lower()


def file_hash(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def parse_download(stem):
    """Name, Nexus number, version and upload time from a Nexus download name. Two styles exist:
    Name-1234-1-2-1699999999   and   Name 1234 1.2 2026-09-11T14-30Z AbC123xyz"""
    stem = re.sub(r'\s*\(\d+\)$', '', stem)
    m = re.match(r'^(.*) (\d{1,6}) (\S+) (\d{4}-\d\d-\d\dT\d\d-\d\dZ) [A-Za-z0-9_\-]+$', stem)
    if m:
        when = calendar.timegm(time.strptime(m.group(4), '%Y-%m-%dT%H-%MZ'))
        return {'name': m.group(1).strip(), 'nexus': m.group(2), 'version': m.group(3), 'stamp': when}
    m = re.match(r'^(.*?)-(\d{1,6})-(.*?)-?(\d{10})$', stem)
    if m:
        return {'name': m.group(1).strip(), 'nexus': m.group(2), 'version': m.group(3).strip('-').replace('-', '.'),
                'stamp': int(m.group(4))}
    return {'name': stem, 'nexus': '', 'version': '', 'stamp': 0}


def squash(name):
    """A name with versions and punctuation removed, to compare folder and download names."""
    name = re.sub(r'(?i)\bv?\d+(\.\d+)+[a-z]?\b|[ _\-]v\d+\b(?!\.\d)', ' ', name)
    return re.sub(r'[^a-z0-9]', '', name.lower())


def zip_names(path):
    try:
        with zipfile.ZipFile(path) as z:
            return z.namelist()
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return None


def seven_zip():
    return next((p for p in (r'C:\Program Files\7-Zip\7z.exe', r'C:\Program Files (x86)\7-Zip\7z.exe',
                             shutil.which('7z') or '') if p and os.path.isfile(p)), None)


def seven_names(path):
    """File names inside a .7z or .rar, or None when they cannot be listed."""
    exe = seven_zip()
    if not exe:
        return None
    try:
        r = subprocess.run([exe, 'l', '-slt', '-ba', '-p-', str(path)], capture_output=True, timeout=30,
                           creationflags=0x08000000 if os.name == 'nt' else 0)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return [line[7:].replace('\\', '/') for line in r.stdout.decode('utf-8', 'replace').splitlines()
            if line.startswith('Path = ')]


def mod_folders(names):
    """Folder names inside an archive that would become mods."""
    found = set()
    for n in names:
        parts = n.replace('\\', '/').split('/')
        for i, part in enumerate(parts):
            if i and (part.upper() in GAME_DIRS or part.lower() == 'mod.toml' or
                      (i == len(parts) - 1 and part.lower().endswith(('.exml', '.mbin')))):
                if parts[i - 1].upper() not in ('GAMEDATA', 'MODS', 'PCBANKS'):
                    found.add(parts[i - 1])
                break
    return found


def categorise(name, files):
    tops = {f.split('/')[0].upper() for f in files if '/' in f}
    text = (name + ' ' + ' '.join(files[:40])).upper()
    if 'AUDIO' in tops or any(f.lower().endswith(('.wem', '.bnk')) for f in files):
        return 'Audio'
    rules = [('Ships & flight', r'SPACESHIP|VEHICLE|SHIP|WARP|FLIGHT'),
             ('Sky & space', r'SKY|SOLAR|GALAXY|BLACK.?HOLE|STAR|PLANET|WEATHER|NEBUL|SPACE.?DUST|PLASMA'),
             ('Graphics', r'GRAPHICS|SHADER|PIPELINE|LIGHT|SHADOW|ENVIRONMENT|BLACK BARS|SPEED'),
             ('Interface', r'UIGLOBALS|HUD|CAMERA|FONT|LANGUAGE|INTRO|WARNING|SCAN|METRIC'),
             ('Gameplay', r'GAMEPLAY|REALITY|REWARD|EXPERIENCE|PLAYER|WALLET|CHART|CORVETTE|PIRATE|TRADE|FRIGATE')]
    for label, rx in rules:
        if re.search(rx, name.upper()):
            return label
    for label, rx in rules:
        if re.search(rx, text):
            return label
    return 'Other'


def tree(top):
    """Every file under a folder with its size and date. scandir gets these while listing, which is much faster
    on Windows than asking about each file again."""
    stack = [('', str(top))]
    while stack:
        prefix, folder = stack.pop()
        try:
            with os.scandir(folder) as found:
                entries = list(found)
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append((prefix + e.name + '/', e.path))
                elif not e.is_dir():
                    yield prefix + e.name, e.stat()
            except OSError:
                continue


class Manager:
    def __init__(self, game, data):
        self.cache, self.sigs = {}, {}       # what was already read, and each file's size and date
        self.last = None                     # the latest scan
        self.ran, self.ran_at = False, -1e9
        self.game = Path(game) if game else None
        self.data = Path(data)
        self.data.mkdir(parents=True, exist_ok=True)

    # ---------- paths ----------
    @property
    def mods_dir(self):
        return self.game / 'GAMEDATA' / 'MODS'

    @property
    def settings(self):
        return self.game / 'Binaries' / 'SETTINGS' / 'GCMODSETTINGS.MXML'

    def valid_game(self, p=None):
        p = Path(p) if p else self.game
        return bool(p) and (p / 'GAMEDATA').is_dir() and (p / 'Binaries').is_dir()

    def load_json(self, name, default):
        try:
            return json.loads((self.data / name).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return default

    def save_json(self, name, value):
        tmp = self.data / (name + '.tmp')
        tmp.write_text(json.dumps(value, indent=1, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, self.data / name)

    def cached(self, kind, path, read):
        """Read a mod file once. It is read again only if its size or date changed."""
        sig = self.sigs.get(path)
        hit = self.cache.get((kind, path))
        if sig and hit and hit[0] == sig:
            return hit[1]
        value = read(path)
        if sig:
            self.cache[(kind, path)] = (sig, value)
        return value

    def game_running(self, max_age=0):
        """Asking Windows takes a moment, so screens may reuse a recent answer. Saving always asks again."""
        if max_age and time.monotonic() - self.ran_at < max_age:
            return self.ran
        self.ran, self.ran_at = self._ask_running(), time.monotonic()
        return self.ran

    def _ask_running(self):
        if os.name != 'nt':
            return False
        try:
            r = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq NMS.exe', '/NH'], capture_output=True, text=True,
                               errors='replace', timeout=10, creationflags=0x08000000)
            return 'nms.exe' in r.stdout.lower()
        except (OSError, subprocess.SubprocessError):
            return False

    def require_closed(self):
        if self.game_running():
            raise ModError("No Man's Sky is running. Close the game first, then try again.")

    # ---------- load order file ----------
    def parse_settings(self):
        if not self.settings.is_file():
            return None
        raw = self.settings.read_bytes()
        text = raw.decode('utf-8-sig')
        starts = [m.start() for m in re.finditer(re.escape(ENTRY), text)]
        entries = []
        if starts:
            end = text.rfind('</Property>')          # closes the outer "Data" list
            end = text.rfind('\n', 0, end) + 1
            head, tail = text[:starts[0]], text[end:]
            bounds = starts + [end]
            for a, b in zip(bounds, bounds[1:]):
                block = text[a:b]

                def val(key, block=block):
                    m = re.search(r'name="%s" value="([^"]*)"' % key, block)
                    return xml_unvalue(m.group(1)) if m else ''
                entries.append({'block': block, 'name': val('Name'), 'priority': int(val('ModPriority') or 0),
                                'enabled': val('Enabled').lower() != 'false'})
        else:
            head, tail = text, ''
        disable_all = bool(re.search(r'name="DisableAllMods" value="true"', text, re.I))
        return {'bom': raw.startswith(b'\xef\xbb\xbf'), 'text': text, 'head': head, 'tail': tail,
                'entries': entries, 'disable_all': disable_all, 'stamp': hashlib.sha1(raw).hexdigest()}

    def new_block(self, name, nl, indent):
        rows = [('Name', xml_value(name)), ('Author', ''), ('ID', '0'), ('AuthorID', '0'), ('LastUpdated', '0'),
                ('ModPriority', '0'), ('Enabled', 'true'), ('EnabledVR', 'true')]
        s = ENTRY + ' _index="0">' + nl
        s += ''.join('%s\t<Property name="%s" value="%s" />%s' % (indent, k, v, nl) for k, v in rows)
        s += '%s\t<Property name="Dependencies" />%s%s</Property>%s%s' % (indent, nl, indent, nl, indent)
        return s

    def apply(self, order, disable_all, stamp, drop_missing=False):
        """order = [{name, enabled}] from winner (top) to bottom."""
        self.require_closed()
        s = self.parse_settings()
        if s is None:
            raise ModError('The game has not created its mod list yet. Start the game once with mods, close it, then press Refresh.')
        if stamp and s['stamp'] != stamp:
            raise ModError('The game changed its mod list since the last scan. Press Refresh and make your change again.')
        if not s['entries']:
            raise ModError('The mod list file has no entries yet. Start the game once with mods, close it, then press Refresh.')
        nl = '\r\n' if '\r\n' in s['text'] else '\n'
        indent = re.search(r'([ \t]*)$', s['head']).group(1)
        want = {}
        for i, o in enumerate(order):
            want[o['name'].upper()] = (i, bool(o['enabled']))
        folders = {p.name.upper() for p in self.mods_dir.iterdir() if p.is_dir()}
        entries = [e for e in s['entries'] if not (drop_missing and e['name'].upper() not in folders)]
        known = {e['name'].upper() for e in entries}
        for key in want:
            if key not in known and key in folders:
                entries.append({'block': self.new_block(key, nl, indent), 'name': key, 'priority': 10 ** 6, 'enabled': True})
        extra = len(want)
        ranked = []
        for e in sorted(entries, key=lambda e: e['priority']):
            if e['name'].upper() in want:
                rank = want[e['name'].upper()][0]
            else:
                rank, extra = extra, extra + 1
            ranked.append((rank, e))
        priority = {id(e): n for n, (_, e) in enumerate(sorted(ranked, key=lambda t: t[0]))}
        blocks = []
        for index, e in enumerate(entries):
            b = e['block']
            enabled = want.get(e['name'].upper(), (0, e['enabled']))[1]
            flag = 'true' if enabled else 'false'
            b = re.sub(r'(%s[^>]*?_index=")\d+(")' % re.escape(ENTRY), r'\g<1>%d\2' % index, b, count=1)
            b = re.sub(r'(name="ModPriority" value=")[^"]*(")', r'\g<1>%d\2' % priority[id(e)], b, count=1)
            b = re.sub(r'(name="Enabled" value=")[^"]*(")', r'\g<1>%s\2' % flag, b, count=1)
            if enabled != e['enabled']:
                b = re.sub(r'(name="EnabledVR" value=")[^"]*(")', r'\g<1>%s\2' % flag, b, count=1)
            blocks.append(b.rstrip(' \t\r\n') + nl + indent)
        body = ''.join(blocks)[:-len(indent) or None]
        text = s['head'] + body + s['tail']
        text = re.sub(r'(name="DisableAllMods" value=")[^"]*(")', r'\g<1>%s\2' % ('true' if disable_all else 'false'),
                      text, count=1)
        ET.fromstring(text.encode('utf-8'))          # never write a broken file
        self.backup('before change')
        tmp = self.settings.with_suffix('.tmp')
        tmp.write_bytes((b'\xef\xbb\xbf' if s['bom'] else b'') + text.encode('utf-8'))
        os.replace(tmp, self.settings)

    # ---------- backups ----------
    def backup(self, reason):
        if not self.settings.is_file():
            return
        d = self.data / 'backups'
        d.mkdir(exist_ok=True)
        base = time.strftime('%Y-%m-%d_%H-%M-%S')
        name, n = base + '.mxml', 1
        while (d / name).exists():
            n += 1
            name = '%s_%d.mxml' % (base, n)
        shutil.copyfile(self.settings, d / name)
        log = self.load_json('backups.json', {})
        log[name] = reason
        for old in sorted(d.glob('*.mxml'), key=lambda p: p.name)[:-60]:
            old.unlink()
            log.pop(old.name, None)
        self.save_json('backups.json', log)

    def backups(self):
        log = self.load_json('backups.json', {})
        d = self.data / 'backups'
        return [{'name': p.name, 'reason': log.get(p.name, '')} for p in sorted(d.glob('*.mxml'), reverse=True)] if d.is_dir() else []

    def restore_backup(self, name):
        self.require_closed()
        src = self.data / 'backups' / Path(name).name
        if not src.is_file():
            raise ModError('Backup not found.')
        content = src.read_bytes()
        self.backup('before restoring ' + src.name)
        self.settings.write_bytes(content)

    # ---------- scanning ----------
    def scan(self):
        if not self.valid_game():
            return {'needGame': True, 'game': str(self.game or '')}
        self.mods_dir.mkdir(parents=True, exist_ok=True)
        self.sigs = {}
        s = self.parse_settings()
        entries = {e['name'].upper(): e for e in (s['entries'] if s else [])}
        notes = self.load_json('notes.json', {})
        meta = self.load_json('meta.json', {})
        mods, targets, issues = [], {}, []
        found_helpers = {}

        def issue(level, mod, title, detail, fix=None):
            issues.append({'level': level, 'mod': mod, 'title': title, 'detail': detail, 'fix': fix})

        folders = sorted((p for p in self.mods_dir.iterdir() if p.is_dir()), key=lambda p: p.name.upper())
        for loose in self.mods_dir.iterdir():
            if loose.is_file():
                issue('warn', None, 'A file is lying loose in MODS: ' + loose.name,
                      'The game expects every mod to be in its own folder. This file is not counted as a mod.')
        for folder in folders:
            files, size, newest = [], 0, 0.0
            for rel, st in tree(folder):
                files.append(rel)
                size += st.st_size
                newest = max(newest, st.st_mtime)
                self.sigs[folder / rel] = (st.st_size, st.st_mtime_ns)
            files.sort()
            mid = folder.name.upper()
            units, game_files, description, loader, toml = 0, 0, '', False, ''
            for rel in files:
                path, ext, upper = folder / rel, os.path.splitext(rel)[1].lower(), rel.upper()
                if rel.lower() == 'mod.toml':
                    t = toml = self.cached('text', path, read_text)
                    m = re.search(r'^description\s*=\s*"(.*)"', t, re.M)
                    description = m.group(1) if m else description
                    loader = '[[patch]]' in t
                elif ext in ('.txt', '.md') and 'README' in upper and not description:
                    lines = [x.strip('#=-* \t') for x in self.cached('text', path, read_text)[:3000].splitlines()]
                    description = ' '.join([x for x in lines if x][:4])[:400]
                if ext == '.pak':
                    issue('error', mid, 'Old type of mod file', '%s is an old .pak file. The current game will probably ignore it. Look for a newer version of this mod.' % rel)
                    continue
                if ext == '.mxml' and not upper.endswith('LOCTABLE.MXML'):
                    issue('error', mid, 'One file will be ignored', '%s ends in .MXML. The game only reads this kind of file if it ends in .EXML.' % rel)
                    continue
                if ext in DOC_EXT or ext == '.mxml':
                    continue
                game_files += 1
                if '/' not in rel:
                    issue('warn', mid, 'One file may be in the wrong place',
                          '%s is not inside a sub-folder such as GLOBALS or METADATA, so the game may not read it.' % rel)
                if ext == '.exml':
                    try:
                        leaves = self.cached('exml', path, exml_leaves)
                    except (ET.ParseError, OSError) as e:
                        issue('warn', mid, 'One file could not be checked', 'I could not read %s, so I cannot tell if it clashes with other mods. It may still work in game. (%s)' % (rel, e))
                        continue
                    units += len(leaves)
                    targets.setdefault(upper[:-5] + '.MBIN', []).append((mid, 'patch', path, leaves))
                else:
                    units += 1
                    targets.setdefault(upper, []).append((mid, 'replace', path, None))
            need = helpers.needed(files, toml)
            for kind in need:
                h = found_helpers.get(kind) or found_helpers.setdefault(kind, dict(helpers.status(self.game, kind), usedBy=[]))
                h['usedBy'].append(mid)
                on_now = entries.get(mid, {}).get('enabled', True)
                if not h['installed']:
                    issue('error' if on_now else 'info', mid, 'Helper missing: ' + h['name'],
                          h['blocked'] or 'This mod does nothing without it. ' + h['how'], 'helper:' + kind)
                    continue
                failed = ['%s (%s)' % (i, h['results'][i][1] or 'no reason given') for i in helpers.patch_ids(toml)
                          if i in h['results'] and not h['results'][i][0]]
                if failed and on_now:
                    issue('warn', mid, 'Part of this mod did not work last time',
                          '%s is installed, but at the game start on %s it reported NOT APPLIED for: %s. '
                          'The mod may need an update for this game version.' % (h['name'], h['time'], ', '.join(failed)),
                          'helper:' + kind)
                else:
                    issue('info', mid, 'Helper installed: ' + (h['name'] + ' ' + h['version']).strip(),
                          'This mod needs it, and it is in the Binaries folder.', 'helper:' + kind)
            if loader or need:
                pass
            elif not game_files:
                issue('warn', mid, 'This folder is empty for the game', 'I found nothing in it that the game would use.')
            if len(files) and all(f.split('/')[0].upper() not in GAME_DIRS for f in files if '/' in f) and any('/' in f for f in files):
                issue('warn', mid, 'Folders may be one level too deep', 'There seems to be an extra folder inside this mod, so the game may not find its files.')
            e = entries.get(mid)
            if s and e is None:
                issue('info', mid, 'New mod', 'The game has not listed it yet. It is added when you save, or the next time the game starts.')
            info = meta.get(mid, {})
            version = info.get('version', '')
            if not version:
                m = re.search(r'(?:[\s_\-]v|\s)(\d+(?:\.\d+)*)$', folder.name, re.I) or re.search(r'_v(\d+(?:\.\d+)*)$', folder.name, re.I)
                version = m.group(1) if m else ''
            hidden = [f for f in files if f.lower().endswith('.hidden')]
            if hidden:
                issue('info', mid, 'Has hidden files (%d)' % len(hidden), 'The game ignores these until you show them again.')
            auto = categorise(folder.name, [f for f in files if not f.lower().endswith('.hidden')])
            mods.append({'stamp': info.get('stamp', 0), 'base': info.get('base', ''), 'id': mid, 'folder': folder.name, 'files': files[:1500], 'fileCount': len(files), 'size': size,
                         'version': version, 'nexus': info.get('nexus', ''), 'installed': info.get('installed', ''),
                         'ownCategory': info.get('category', ''), 'autoCategory': auto,
                         'modified': newest, 'category': info.get('category') or auto, 'units': units,
                         'description': description, 'loader': loader, 'helpers': need, 'ownMod': bool(info.get('own')), 'priority': e['priority'] if e else None,
                         'enabled': e['enabled'] if e else True, 'listed': e is not None,
                         'note': notes.get(mid, '')})
        mods.sort(key=lambda m: (m['priority'] is None, m['priority'] or 0, m['id']))

        present = {m['id'] for m in mods}
        missing = [e['name'] for k, e in entries.items() if k not in present]
        if missing:
            issue('info', None, 'Leftover names in the game\'s list (%d)' % len(missing),
                  'These mods are no longer installed: ' + ', '.join(missing), 'clean')
        if s is None:
            issue('warn', None, 'Start the game once first', 'The game has not made its mod list yet. Start it once, close it, then press Refresh.')
        families = {}
        for m in mods:
            stem = re.sub(r'[\s_\-]*(V\d+(\.\d+)*|\d+\.\d+(\.\d+)*)$', '', m['id'])
            families.setdefault(stem, []).append(m)
        for stem, group in families.items():
            active = [m['folder'] for m in group if m['enabled']]
            if len(active) > 1:
                issue('warn', None, 'Two versions of the same mod are on', ', '.join(active) + '. Switch one of them off.')

        self.cache = {k: v for k, v in self.cache.items() if k[1] in self.sigs}    # forget removed files
        self.last = {'needGame': False, 'helpers': list(found_helpers.values()), 'game': str(self.game), 'mods': mods, 'pairs': self.compare(targets, issues),
                'targets': [[t, [[u[0], u[1]] for u in users]] for t, users in sorted(targets.items())],
                'layout': self.load_json('layout.json', {'seps': [], 'view': []}),
                'issues': issues, 'disableAll': bool(s and s['disable_all']), 'stamp': s['stamp'] if s else None,
                'hasSettings': bool(s and s['entries']), 'running': self.game_running(max_age=10),
                'reviewed': self.load_json('reviewed.json', {})}
        return self.last

    def compare(self, targets, issues):
        pairs = {}

        def digest(p):
            return self.cached('hash', p, file_hash)

        def length(p):
            sig = self.sigs.get(p)
            return sig[0] if sig else p.stat().st_size

        for target, users in targets.items():
            for i in range(len(users)):
                for j in range(i + 1, len(users)):
                    a, b = users[i], users[j]
                    if a[0] == b[0]:
                        continue
                    if a[0] > b[0]:
                        a, b = b, a
                    item = {'path': target, 'keys': [], 'shared': 0}
                    if a[1] == 'replace' and b[1] == 'replace':
                        equal = length(a[2]) == length(b[2]) and digest(a[2]) == digest(b[2])
                        item['type'] = 'same' if equal else 'replace'
                    elif a[1] == 'patch' and b[1] == 'patch':
                        shared = [k for k in a[3] if k in b[3]]
                        diff = [k for k in shared if not same_value(a[3][k], b[3][k])]
                        item['shared'] = len(diff)
                        item['keys'] = [[k, a[3][k], b[3][k]] for k in diff[:KEY_CAP]]
                        item['ids'] = [hashlib.md5(k.encode()).hexdigest()[:10] for k in diff]
                        item['type'] = 'clash' if diff else ('same' if shared and len(shared) == len(a[3]) == len(b[3]) else 'merge')
                    else:
                        item['type'] = 'stack'
                        item['base'] = a[0] if a[1] == 'replace' else b[0]
                    pairs.setdefault((a[0], b[0]), []).append(item)
        return [{'a': k[0], 'b': k[1], 'files': sorted(v, key=lambda f: f['path'])} for k, v in sorted(pairs.items())]

    # ---------- notes / profiles ----------
    def set_reviewed(self, key, sig):
        r = self.load_json('reviewed.json', {})
        if sig:
            r[key] = sig
        else:
            r.pop(key, None)
        self.save_json('reviewed.json', r)

    def set_note(self, mod, note):
        notes = self.load_json('notes.json', {})
        if note.strip():
            notes[mod] = note[:2000]
        else:
            notes.pop(mod, None)
        self.save_json('notes.json', notes)

    def profiles(self):
        return self.load_json('profiles.json', {})

    def save_profile(self, name, order):
        name = name.strip()[:60]
        if not name:
            raise ModError('Give the setup a name.')
        p = self.profiles()
        p[name] = {'saved': time.strftime('%Y-%m-%d %H:%M'),
                   'order': [{'name': o['name'], 'enabled': bool(o['enabled'])} for o in order]}
        self.save_json('profiles.json', p)

    def delete_profile(self, name):
        p = self.profiles()
        p.pop(name, None)
        self.save_json('profiles.json', p)

    # ---------- remove / restore / install ----------
    def mod_folder(self, mid):
        for p in self.mods_dir.iterdir():
            if p.is_dir() and p.name.upper() == mid.upper():
                return p
        raise ModError('Mod folder not found: ' + mid)

    def park(self, folder):
        d = self.data / 'removed' / (time.strftime('%Y%m%d-%H%M%S') + '-' + str(time.time_ns() % 100000))
        d.mkdir(parents=True)
        shutil.move(str(folder), str(d / folder.name))

    def remove(self, mid):
        self.require_closed()
        self.park(self.mod_folder(mid))

    def remove_many(self, ids):
        """Take several mods out of the game at once. They go to the manager's storage, so Undo can bring them back."""
        self.require_closed()
        done, skipped = [], []
        for mid in dict.fromkeys(ids):
            try:
                self.park(self.mod_folder(mid))
                done.append(mid)
            except (ModError, OSError) as e:
                skipped.append([mid, str(e)])
        return {'done': done, 'skipped': skipped}

    def _target_folder(self, dest):
        d = Path(str(dest or '').strip().strip('"'))
        if not str(d) or str(d) == '.':
            raise ModError('Choose a folder first.')
        if not d.is_absolute():
            raise ModError('Type the full folder path, for example D:\\Mods backup.')
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise ModError('That folder could not be made or opened. Choose another one.')
        top = self.mods_dir.resolve()
        here = d.resolve()
        if here == top or top in here.parents:
            raise ModError('Choose a folder outside the game MODS folder.')
        return here

    def send_many(self, ids, dest, move):
        """Move or copy mod folders to a folder of the person's choice."""
        if move:
            self.require_closed()
        target = self._target_folder(dest)
        done, skipped = [], []
        for mid in dict.fromkeys(ids):
            try:
                src = self.mod_folder(mid)
                out = target / src.name
                if out.exists():
                    skipped.append([mid, 'a folder with this name is already there'])
                    continue
                if move:
                    shutil.move(str(src), str(out))
                else:
                    shutil.copytree(src, out)
                done.append(mid)
            except (ModError, OSError, shutil.Error) as e:
                skipped.append([mid, str(e)[:120]])
        return {'done': done, 'skipped': skipped, 'folder': str(target)}

    def removed(self):
        d = self.data / 'removed'
        out = []
        for slot in sorted(d.iterdir(), reverse=True) if d.is_dir() else []:
            for f in slot.iterdir() if slot.is_dir() else []:
                out.append({'slot': slot.name, 'folder': f.name})
        return out

    def restore_mod(self, slot, folder):
        self.require_closed()
        src = self.data / 'removed' / Path(slot).name / Path(folder).name
        if not src.is_dir():
            raise ModError('Removed mod not found.')
        if (self.mods_dir / src.name).exists():
            raise ModError('A mod folder called "%s" is already installed. Remove it first.' % src.name)
        shutil.move(str(src), str(self.mods_dir / src.name))
        try:
            src.parent.rmdir()
        except OSError:
            pass

    def install(self, filename, archive, replace=False, pick=None):
        self.require_closed()
        filename = Path(filename.replace('\\', '/')).name
        ext = os.path.splitext(filename)[1].lower()
        if ext not in ('.zip', '.7z', '.rar'):
            raise ModError('Choose a .zip, .7z or .rar file.')
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'x'
            out.mkdir()
            if ext == '.zip':
                try:
                    with zipfile.ZipFile(archive) as z:
                        for n in z.namelist():
                            parts = n.replace('\\', '/').split('/')
                            if n.startswith(('/', '\\')) or '..' in parts or ':' in n:
                                raise ModError('Unsafe file path inside the archive. Not installed.')
                        z.extractall(out)
                except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
                    raise ModError('Could not open the zip: %s' % e)
            else:
                exe = next((p for p in (r'C:\Program Files\7-Zip\7z.exe', r'C:\Program Files (x86)\7-Zip\7z.exe',
                                        shutil.which('7z') or '') if p and os.path.isfile(p)), None)
                if not exe:
                    raise ModError('7-Zip was not found, so only .zip files can be installed.')
                r = subprocess.run([exe, 'x', '-y', '-p-', '-o' + str(out), str(archive)], capture_output=True,
                                   creationflags=0x08000000 if os.name == 'nt' else 0)
                if r.returncode != 0:
                    raise ModError('7-Zip could not extract this file (damaged or password protected).')
            everything = list(out.rglob('*'))
            if any(p.is_symlink() for p in everything):
                raise ModError('The archive contains links. Not installed.')
            bad = [p.name for p in everything if p.suffix.lower() in PROGRAMS]
            if bad:
                raise ModError('This archive contains program files (%s). Those are not normal game mods, so I will not install them.' % ', '.join(bad[:4]))
            info = self.file_info(filename)
            roots = self.find_roots(out, info['name'] or os.path.splitext(filename)[0])
            if not roots:
                raise ModError('No game mod files found inside (nothing like GLOBALS, METADATA, TEXTURES or .EXML/.MBIN).')
            names = [n.upper() for n, _ in roots]
            if len(roots) > 1 and pick is None:
                return {'choose': [{'name': n, 'where': p.relative_to(out).as_posix()} for n, p in roots]}
            if pick is not None:
                roots = [r for i, r in enumerate(roots) if i in pick]
                names = [n.upper() for n, _ in roots]
                if not roots:
                    raise ModError('Nothing was chosen.')
            if len(names) != len(set(names)):
                raise ModError('Two of the chosen options have the same folder name. Choose only one of them.')
            clash = [name for name, _ in roots if any(p.name.upper() == name.upper() for p in self.mods_dir.iterdir())]
            if clash and not replace:
                return {'exists': clash}
            for name, src in roots:
                if name in clash:
                    self.park(self.mod_folder(name))
                shutil.move(str(src), str(self.mods_dir / name))
            for name, _ in roots:
                self.set_meta(name.upper(), {'version': info['version'], 'nexus': info['nexus'], 'source': filename,
                                             'stamp': info.get('stamp', 0), 'base': squash(info['name']),
                                             'installed': time.strftime('%Y-%m-%d')})
            return {'installed': [n for n, _ in roots]}

    def file_info(self, filename):
        """Name, version and Nexus number of a download: from Nexus if we fetched it, else from the file name."""
        info = parse_download(os.path.splitext(filename)[0])
        info.update(self.load_json('nexus_files.json', {}).get(filename, {}))
        return info

    def find_roots(self, top, fallback):
        def clean(n):
            return re.sub(r'[<>:"/\\|?*]', '', n).strip(' .') or 'NewMod'

        def is_mod(d):
            return any(c.is_dir() and c.name.upper() in GAME_DIRS for c in d.iterdir()) or \
                any(c.is_file() and c.suffix.lower() in ('.exml', '.mbin') or c.name.lower() == 'mod.toml' for c in d.iterdir())

        def search(d, name, depth):
            if is_mod(d):
                return [(clean(name), d)]
            if depth > 4:
                return []
            found = []
            for c in sorted(d.iterdir()):
                if c.is_dir():
                    inner = name if c.name.upper() in ('GAMEDATA', 'MODS', 'PCBANKS') else c.name
                    found += search(c, inner, depth + 1)
            return found

        return search(top, fallback, 0)

    # ---------- downloads ----------
    def downloads_dir(self):
        d = self.load_json('config.json', {}).get('downloads')
        return Path(d) if d else Path.home() / 'Downloads'

    def set_downloads(self, path):
        path = path.strip().strip('"')
        if not os.path.isdir(path):
            raise ModError('That folder does not exist.')
        c = self.load_json('config.json', {})
        c['downloads'] = path
        self.save_json('config.json', c)

    def download_path(self, name):
        root = self.downloads_dir().resolve()
        p = (root / name).resolve()
        if root not in p.parents or not p.is_file() or p.suffix.lower() not in ('.zip', '.7z', '.rar'):
            raise ModError('That download is no longer there.')
        return p

    def delete_download(self, name):
        self.download_path(name).unlink()

    def archives(self):
        """Archives in the downloads folder and one folder below it (download helpers sort into subfolders)."""
        root = self.downloads_dir()
        out = []
        for pattern in ('*', '*/*'):
            try:
                for p in root.glob(pattern):
                    if p.suffix.lower() in ('.zip', '.7z', '.rar') and p.is_file():
                        st = p.stat()
                        out.append((p.relative_to(root).as_posix(), p, st))
            except OSError:
                pass
        return out

    def downloads(self):
        meta = self.load_json('meta.json', {}).values()
        used = {m.get('source') for m in meta}
        have = {(m.get('nexus'), m.get('base')) for m in meta if m.get('nexus')}
        out = []
        for rel, p, st in self.archives():
            info = self.file_info(p.name)
            done = p.name in used or (info['nexus'], squash(info['name'])) in have
            out.append(dict(info, file=rel, size=st.st_size, time=st.st_mtime, installed=done))
        out.sort(key=lambda x: -x['time'])
        return {'folder': str(self.downloads_dir()), 'files': out[:300]}

    def autolink(self):
        """Give installed mods their Nexus number and version, using the archives still in Downloads."""
        if not self.valid_game() or not self.mods_dir.is_dir():
            return 0
        meta = self.load_json('meta.json', {})
        todo = {p.name.upper(): p.name for p in self.mods_dir.iterdir()
                if p.is_dir() and not meta.get(p.name.upper(), {}).get('nexus')}
        if not todo:
            return 0
        found = {}
        for rel, p, st in sorted(self.archives(), key=lambda a: a[2].st_mtime):
            info = self.file_info(p.name)
            if not info['nexus']:
                continue
            inside = self.inside(p, st)
            for mid, folder in todo.items():
                if mid in inside or (squash(folder) and squash(folder) == squash(info['name'])):
                    found[mid] = (info, p.name)      # newest archive wins
        for mid, (info, source) in found.items():
            entry = meta.get(mid, {})
            entry.update({'nexus': info['nexus'], 'version': info['version'], 'stamp': info.get('stamp', 0),
                          'base': squash(info['name']), 'source': source})
            meta[mid] = {k: v for k, v in entry.items() if v}
        if found:
            self.save_json('meta.json', meta)
        return len(found)

    def inside(self, path, st):
        """The mod folders inside an archive (remembered, because listing big archives takes time)."""
        key = '%s|%d|%d' % (path.name, st.st_size, st.st_mtime)
        if not hasattr(self, 'listed'):
            self.listed = {}
        if key not in self.listed:
            names = zip_names(path) if path.suffix.lower() == '.zip' else seven_names(path)
            self.listed[key] = {f.upper() for f in mod_folders(names or [])}
        return self.listed[key]

    def unlinked(self):
        """Installed mods without a Nexus number, each with the reason in plain words."""
        meta = self.load_json('meta.json', {})
        archives = self.archives() if self.valid_game() else []
        out = []
        for folder in sorted((p for p in self.mods_dir.iterdir() if p.is_dir()), key=lambda p: p.name.upper()):
            mid = folder.name.upper()
            info = meta.get(mid, {})
            if info.get('nexus'):
                continue
            match = None
            for rel, p, st in archives:
                if mid in self.inside(p, st) or squash(folder.name) and squash(folder.name) == squash(self.file_info(p.name)['name']):
                    match = rel
                    if self.file_info(p.name)['nexus']:
                        break
            if info.get('own'):
                why, fix = 'You marked it as not from Nexus.', ''
            elif match:
                why = 'I found "%s" in your Downloads, but its name has no Nexus number. It was renamed, or it came from somewhere else.' % match
                fix = 'If it is on Nexus, press "Find on Nexus" or paste the page address.'
            else:
                why = 'No download file for it is in your Downloads folder. It was copied in by hand, made by you, or the download was deleted.'
                fix = 'If it is on Nexus, press "Find on Nexus" or paste the page address. If you made it, press "Not from Nexus".'
            out.append({'id': mid, 'folder': folder.name, 'why': why, 'fix': fix, 'own': bool(info.get('own'))})
        return out

    def link_mod(self, mid, address):
        text = str(address).strip()
        m = re.search(r'mods/(\d+)', text)
        number = m.group(1) if m else text
        if not number.isdigit() or len(number) > 7:
            raise ModError('Paste the address of the mod page on Nexus, or just its number.')
        self.mod_folder(mid)
        self.set_meta(mid, {'nexus': number, 'own': False})

    def mark_own(self, mid, own):
        self.mod_folder(mid)
        self.set_meta(mid, {'own': bool(own)})

    # ---------- mod info, rename, copies, hidden files ----------
    def set_meta(self, mid, values):
        meta = self.load_json('meta.json', {})
        entry = meta.get(mid, {})
        entry.update(values)
        meta[mid] = {k: v for k, v in entry.items() if v}
        self.save_json('meta.json', meta)

    def edit_info(self, mid, category, version, nexus):
        nexus = nexus.strip()
        m = re.search(r'mods/(\d+)', nexus)
        nexus = m.group(1) if m else nexus
        if nexus and not nexus.isdigit():
            raise ModError('The Nexus number must be digits, or paste the mod page address.')
        meta = self.load_json('meta.json', {})
        entry = meta.get(mid, {})
        entry.update({'category': category.strip()[:40], 'version': version.strip()[:30], 'nexus': nexus})
        meta[mid] = {k: v for k, v in entry.items() if v}
        self.save_json('meta.json', meta)

    def rename(self, mid, new):
        self.require_closed()
        new = new.strip()
        if not new or new.endswith('.') or re.search(r'[<>:"/\\|?*\x00-\x1f]', new) or len(new) > 80:
            raise ModError('That name cannot be used for a folder.')
        folder = self.mod_folder(mid)
        nid = new.upper()
        if nid != mid and any(p.name.upper() == nid for p in self.mods_dir.iterdir()):
            raise ModError('Another mod already has that name.')
        s = self.parse_settings()
        folder.rename(folder.with_name(new))
        if s and any(e['name'].upper() == mid for e in s['entries']):
            self.backup('before renaming ' + folder.name)
            old = next(e['block'] for e in s['entries'] if e['name'].upper() == mid)
            block = re.sub(r'(name="Name" value=")[^"]*(")', lambda m: m.group(1) + xml_value(nid) + m.group(2), old, count=1)
            self.settings.write_bytes((b'\xef\xbb\xbf' if s['bom'] else b'') + s['text'].replace(old, block, 1).encode('utf-8'))
        for name in ('notes.json', 'meta.json'):
            d = self.load_json(name, {})
            if mid in d:
                d[nid] = d.pop(mid)
                self.save_json(name, d)
        profiles = self.profiles()
        for p in profiles.values():
            for o in p['order']:
                if o['name'] == mid:
                    o['name'] = nid
        self.save_json('profiles.json', profiles)
        layout = self.load_json('layout.json', {'seps': [], 'view': []})
        layout['view'] = [nid if v == mid else v for v in layout.get('view', [])]
        self.save_json('layout.json', layout)
        return {'id': nid}

    def copy_mod(self, mid):
        folder = self.mod_folder(mid)
        d = self.data / 'copies' / (time.strftime('%Y%m%d-%H%M%S') + '-' + str(time.time_ns() % 100000))
        shutil.copytree(folder, d / folder.name)

    def copies(self):
        d = self.data / 'copies'
        return [{'slot': s.name, 'folder': f.name} for s in sorted(d.iterdir(), reverse=True) for f in s.iterdir()] if d.is_dir() else []

    def use_copy(self, slot, folder):
        self.require_closed()
        src = self.data / 'copies' / Path(slot).name / Path(folder).name
        if not src.is_dir():
            raise ModError('Copy not found.')
        target = self.mods_dir / src.name
        if target.exists():
            self.park(target)
        shutil.copytree(src, target)

    def hide_file(self, mid, rel, hide):
        self.require_closed()
        folder = self.mod_folder(mid).resolve()
        p = (folder / rel).resolve()
        if folder not in p.parents or not p.is_file():
            raise ModError('File not found. Press Refresh.')
        if hide:
            q = p.with_name(p.name + '.hidden')
        elif p.name.lower().endswith('.hidden'):
            q = p.with_name(p.name[:-7])
        else:
            return
        if q.exists():
            raise ModError('A file with that name is already there.')
        p.rename(q)

    def save_layout(self, seps, view):
        clean = [{'id': str(x['id'])[:20], 'name': str(x['name'])[:50], 'color': str(x.get('color', ''))[:10],
                  'closed': bool(x.get('closed'))} for x in seps[:200]]
        self.save_json('layout.json', {'seps': clean, 'view': [str(v)[:200] for v in view[:5000]]})
