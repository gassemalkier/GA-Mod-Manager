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


SIGNATURES = ((b'PK\x03\x04', 'zip'), (b'PK\x05\x06', 'zip'), (b'Rar!\x1a\x07', 'rar'), (b'7z\xbc\xaf\x27\x1c', '7z'))


def archive_kind(path):
    """What a file really is, read from its first bytes: 'zip', 'rar' or '7z' (None if unknown).
    A .rar that someone renamed to .zip is still a rar, so the name is not trusted."""
    try:
        with open(path, 'rb') as f:
            head = f.read(8)
    except OSError:
        return None
    return next((kind for sig, kind in SIGNATURES if head.startswith(sig)), None)


def archive_state(path, st=None, cache=None):
    """'ready', 'writing' (a browser may still be saving it) or 'broken' (it stayed unreadable for 10 minutes)."""
    try:
        st = st or os.stat(path)
    except OSError:
        return 'broken'
    key = (str(path), st.st_size, st.st_mtime_ns)
    if cache is not None and key in cache:
        return cache[key]
    age = time.time() - st.st_mtime
    kind = archive_kind(path)
    if age < 3 or not st.st_size:
        return 'writing'
    if kind is None:
        state = 'writing' if age < 120 else 'broken'
    elif kind == 'zip' and zip_names(path) is None:     # a zip keeps its list of files at the end: not there yet means not finished
        state = 'writing' if age < 600 else 'broken'
    else:
        state = 'ready'
    if cache is not None and state != 'writing':
        cache[key] = state
    return state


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
            return r.returncode != 0 or 'nms.exe' in r.stdout.lower()
        except (OSError, subprocess.SubprocessError):
            return True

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
                if ext in DOC_EXT or ext in ('.mxml', '.dll'):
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
            need = helpers.needed(files, toml) + helpers.by_name(folder.name, meta.get(mid, {}).get('nexus', ''))
            for kind in need:
                h = found_helpers.get(kind) or found_helpers.setdefault(kind, dict(helpers.status(self.game, kind), usedBy=[]))
                if mid not in h['usedBy']:
                    h['usedBy'].append(mid)
                on_now = entries.get(mid, {}).get('enabled', True)
                if not h['installed']:
                    issue('error' if on_now else 'info', mid, ('Helper switched off: ' if h.get('off') else 'Helper missing: ') + h['name'],
                          h['blocked'] or ('This mod does nothing without it. ' + ('It is switched off in the Helper programs list below the mods.' if h.get('off') else h['how'])), 'helper:' + kind)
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
                         'description': description, 'loader': loader, 'helpers': need, 'ownMod': bool(info.get('own')), 'paused': bool(info.get('paused')), 'priority': e['priority'] if e else None,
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
        for kind in ('ghaziao', 'nozavolochen', 'asi'):     # helpers that are installed show up even if no mod needs them yet
            if kind not in found_helpers:
                h = helpers.status(self.game, kind)
                if h['installed'] or h.get('off') or kind == 'ghaziao':
                    found_helpers[kind] = dict(h, usedBy=[])
        reg = self.load_json('native.json', {})
        changed = False
        for key, (pretty, fname) in helpers.OWN_FILES.items():      # a known mod's own file that was never registered (installed by hand, or by an older manager)
            ids = [m['id'] for m in mods if m['nexus'] == key or squash(m['folder']).startswith(squash(pretty))]
            rec = reg.get(fname.lower())
            if not ids or (rec and rec.get('plugin')):
                continue
            if rec is None:
                found = next((p for p in (self.game / 'Binaries' / (fname + x) for x in ('', helpers.OFF_OWN, helpers.OFF))
                              if p.is_file() and not self.known_holder(p, True)), None)
                if not found:
                    continue
                rec = reg[fname.lower()] = {'file': fname, 'name': pretty, 'base': squash(pretty), 'nexus': key, 'sha': helpers.sha(found), 'mods': []}
                changed = True
            for i in ids:
                if i not in rec['mods']:
                    rec['mods'].append(i)
                    changed = True
        if changed:
            self.save_json('native.json', reg)
        noza = helpers.status(self.game, 'nozavolochen')
        for rec in reg.values():
            kind = 'own:' + rec['file']
            plugin = bool(rec.get('plugin'))
            path, on = self.own_locate(rec)
            users = [m for m in rec.get('mods', []) if any(x['id'] == m for x in mods)]
            installed = bool(path and on and (noza['installed'] or not plugin))
            how = ('It runs through Nozavolochen. Install Nozavolochen too (see Helper programs) and keep both switched on.' if plugin
                   else 'This file came with the mod. Install the mod again from your Downloads to put it back.')
            h = {'id': kind, 'installed': installed, 'off': bool(path and not on), 'blocked': '', 'version': '', 'time': '', 'results': {},
                 'name': '%s (%s)' % (rec['name'], rec['file']), 'nexus': str(rec.get('nexus') or ''),
                 'site': 'https://www.nexusmods.com/nomanssky/mods/%s' % rec['nexus'] if rec.get('nexus') else '',
                 'file': rec['file'], 'how': how, 'usedBy': users, 'plugin': plugin,
                 'canTogether': rec['file'].lower() == 'xinput9_1_0.dll'}
            found_helpers[kind] = h
            if not installed:
                for m in users:
                    on_now = entries.get(m, {}).get('enabled', True)
                    issue('error' if on_now else 'info', m, ('Helper switched off: ' if h['off'] else 'Helper missing: ') + h['name'],
                          'This mod does nothing without it. ' + ('It is switched off in the Helper programs list below the mods.' if h['off'] else how), 'helper:' + kind)
        groups = {}                    # helpers that need the same file name: only one of them can run
        for h in found_helpers.values():
            f = (h.get('file') or '').lower()
            if f and not h.get('plugin') and (h['installed'] or h.get('off')):
                groups.setdefault(f, []).append(h)
        for f, hs in groups.items():
            if len(hs) > 1:
                active = next((x['name'] for x in hs if x['installed']), '')
                for x in hs:
                    x.update(sharedFile=f, activeName=active, shares=[y['name'] for y in hs if y is not x])
        self.last = {'needGame': False,  'helpers': list(found_helpers.values()), 'game': str(self.game), 'mods': mods, 'pairs': self.compare(targets, issues),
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

    def install(self, filename, archive, replace=False, pick=None, native=False, update=None):
        self.require_closed()
        filename = Path(filename.replace('\\', '/')).name
        ext = os.path.splitext(filename)[1].lower()
        if ext not in ('.zip', '.7z', '.rar'):
            raise ModError('Choose a .zip, .7z or .rar file.')
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'x'
            out.mkdir()
            kind = archive_kind(archive) or ext.lstrip('.')      # trust the file's contents, not its name
            if kind == 'zip':
                try:
                    with zipfile.ZipFile(archive) as z:
                        for n in z.namelist():
                            parts = n.replace('\\', '/').split('/')
                            if n.startswith(('/', '\\')) or '..' in parts or ':' in n:
                                raise ModError('Unsafe file path inside the archive. Not installed.')
                        z.extractall(out)
                except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
                    raise ModError('I could not open this zip (%s). It is damaged, or your browser has not finished saving it. '
                                   'Wait until the download is done and press Install again. If it still fails, download it again.' % e)
            else:
                self.extract_other(archive, out, '.rar' if kind == 'rar' else '.7z')
            everything = list(out.rglob('*'))
            if any(p.is_symlink() for p in everything):
                raise ModError('The archive contains links. Not installed.')
            bad = [p.name for p in everything if p.suffix.lower() in PROGRAMS]
            if update is not None:
                if not any(p.is_file() and p.suffix.lower() in ('.mbin', '.exml', '.mxml', '.dds', '.wem', '.bnk', '.pc', '.fnt', '.ttf') for p in everything):
                    raise ModError('This archive has no recognized game data.')
                if bad or any(getattr(p, 'is_junction', lambda: False)() for p in everything):
                    raise ModError('This update needs manual review for program files or links.')
                roots = self.find_roots(out, update['name'])
                if len(roots) != 1:
                    raise ModError('Choose a mod variant manually.')
                name, src = roots[0]
                if not squash(name) or squash(name) != squash(update['id']):
                    raise ModError('The new folder name differs. Review this update manually.')
                return self.replace_update(src, update)
            known = helpers.known_helper(everything)
            if known and not self.find_roots(out, 'x'):
                return self.install_core(known[1], filename, known[0])
            info = self.file_info(filename)
            roots = self.find_roots(out, info['name'] or os.path.splitext(filename)[0])
            progs = [p for p in everything if p.is_file() and p.suffix.lower() in PROGRAMS]
            if progs and not roots:
                raise ModError('This archive contains program files (%s). Those are not normal game mods, so I will not install them.' % ', '.join(sorted({p.name for p in progs})[:4]))
            # a mod may bring its own .dll for the Binaries folder, next to its mod folders (not inside them)
            natives = [p for p in progs if p.suffix.lower() == '.dll' and not any(r in p.parents for _, r in roots)
                       and len(p.relative_to(out).parts) <= 2]
            # a Nozavolochen mod names its own plugin .dll in mod.toml (plugin = "File.dll"); it stays inside the mod folder
            plugins = []
            for _, r in roots:
                toml = r / 'mod.toml'
                named = re.search(r'^\s*plugin\s*=\s*"([^"/\\]+)"', self.cached('text', toml, read_text), re.M) if toml.is_file() else None
                if named:
                    plugins += [p for p in progs if p.parent == r and p.name.lower() == named[1].lower()]
            if len(natives) + len(plugins) != len(progs):
                raise ModError('This archive contains program files (%s). Those are not normal game mods, so I will not install them.' % ', '.join(sorted({p.name for p in progs if p not in natives and p not in plugins})[:4]))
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
            if natives:
                reg = self.load_json('native.json', {})
                for p in natives:
                    if reg.get(p.name.lower(), {}).get('plugin'):
                        continue
                    for suffix in ('', helpers.OFF, helpers.OFF_OWN):
                        cur = self.game / 'Binaries' / (p.name + suffix)
                        if cur.is_file() and helpers.sha(cur) != helpers.sha(p) and not self.known_holder(cur, True) and \
                                reg.get(p.name.lower(), {}).get('base') != squash(info['name']):
                            raise ModError('The Binaries folder already has a different file called %s (from another mod or program). '
                                           'Only one can be there. I did not install anything.' % p.name)
            if (natives or plugins) and not native:
                return {'native': [{'file': p.name, 'size': p.stat().st_size, 'where': 'binaries'} for p in natives] +
                                  [{'file': p.name, 'size': p.stat().st_size, 'where': 'plugin'} for p in plugins],
                        'mod': info['name'] or filename}
            clash = [name for name, _ in roots if any(p.name.upper() == name.upper() for p in self.mods_dir.iterdir())]
            if clash and not replace:
                return {'exists': clash}
            for name, src in roots:
                if name in clash:
                    self.park(self.mod_folder(name))
                shutil.move(str(src), str(self.mods_dir / name))
            notes = []
            if natives:
                reg = self.load_json('native.json', {})
                for p in natives:
                    plug = reg.get(p.name.lower(), {}).get('plugin')
                    d = (self.mods_dir / plug['folder']) if plug else self.game / 'Binaries'
                    fn = plug['file'] if plug else p.name
                    d.mkdir(parents=True, exist_ok=True)
                    holder = '' if plug else self.known_holder(d / fn)          # Nozavolochen or Core already has this file name
                    for suffix in ('', helpers.OFF_OWN, helpers.OFF):
                        old = d / (fn + suffix)
                        if old.is_file() and not self.known_holder(old, True):    # remove an older copy of this mod's own file
                            old.unlink()
                    shutil.copy2(str(p), str(d / (fn + (helpers.OFF_OWN if holder else ''))))
                    if holder:
                        notes.append('%s already uses the file name %s, so this mod\'s file was installed switched OFF. '
                                     'Switch it on in Helper programs when you want it (the other one then turns off).' % (holder, fn))
                    reg[p.name.lower()] = {'plugin': plug} if plug else {}
                    reg[p.name.lower()] |= {'file': p.name, 'name': info['name'] or os.path.splitext(filename)[0], 'base': squash(info['name']),
                                           'nexus': info['nexus'], 'sha': helpers.sha(p), 'mods': [n.upper() for n, _ in roots]}
                self.save_json('native.json', reg)
            for name, _ in roots:
                self.set_meta(name.upper(), {'version': info['version'], 'nexus': info['nexus'], 'source': filename,
                                             'stamp': info.get('stamp', 0), 'base': squash(info['name']),
                                             'installed': time.strftime('%Y-%m-%d')})
            return {'installed': [n for n, _ in roots] + ([', '.join(p.name for p in natives) + ' (in Binaries)'] if natives else []),
                    'mods': [n for n, _ in roots], 'note': ' '.join(notes)}

    # ---- helpers that came with a mod (kind "own:<file>") may live in Binaries, or inside Nozavolochen as a plugin
    def own_rec(self, kind):
        return self.load_json('native.json', {}).get(kind[4:].lower())

    def own_dir(self, rec):
        return (self.mods_dir / rec['plugin']['folder']) if rec.get('plugin') else (self.game / 'Binaries')

    def own_file(self, rec):
        return rec['plugin']['file'] if rec.get('plugin') else rec['file']

    def known_holder(self, path, any_suffix=False):
        """Name of the known helper (Nozavolochen, GhaziAO Core) whose file this is, else ''."""
        if not path.is_file():
            return ''
        data = helpers._read(path)
        base = path.name[:-len(helpers.OFF)] if any_suffix and path.name.endswith(helpers.OFF) else path.name
        for kind in ('nozavolochen', 'ghaziao'):
            if base.lower() in [n.lower() for n in helpers._names(kind)] and any(m in data for m in helpers._marks(kind)):
                return helpers.status(self.game, kind)['name']
        return ''

    def own_locate(self, rec):
        d, f = self.own_dir(rec), self.own_file(rec)
        suffixes = (('', True), ('.off', False)) if rec.get('plugin') else (('', True), (helpers.OFF_OWN, False), (helpers.OFF, False))
        for suffix, on in suffixes:
            path = d / (f + suffix)
            if path.is_file() and (rec.get('plugin') or not rec.get('sha') or helpers.sha(path) == rec['sha']):
                return path, on
        return None, False

    def free_name(self, name, keep):
        """Make the file name `name` in Binaries free by switching off whichever known helper holds it. Returns its name."""
        cur = self.game / 'Binaries' / name
        if not cur.is_file():
            return ''
        data = helpers._read(cur)
        for kind in ('nozavolochen', 'ghaziao'):
            if kind != keep and name.lower() in [n.lower() for n in helpers._names(kind)] and any(m in data for m in helpers._marks(kind)):
                off = cur.with_name(name + helpers.OFF)
                if off.exists():
                    raise ModError('%s is already stored switched off in Binaries. Delete it first.' % helpers.status(self.game, kind)['name'])
                cur.rename(off)
                return helpers.status(self.game, kind)['name']
        rec = self.load_json('native.json', {}).get(name.lower())
        if rec and not rec.get('plugin') and not keep.startswith('own:') and (not rec.get('sha') or helpers.sha(cur) == rec['sha']):
            off = cur.with_name(name + helpers.OFF_OWN)
            if off.exists():
                raise ModError('The mod file %s is already stored switched off in Binaries. Delete it first.' % name)
            cur.rename(off)
            return rec['name']
        raise ModError('A file called %s is already in the Binaries folder (another program or mod). Only one can use that name. I did not change anything.' % name)

    def helper_together(self, kind, on):
        """Move a mod's own xinput9_1_0.dll into a mod folder, so Nozavolochen loads it as a plugin and the file name is free."""
        self.require_closed()
        reg = self.load_json('native.json', {})
        rec = reg.get(kind[4:].lower())
        if not rec:
            raise ModError('I do not know this helper.')
        binaries = self.game / 'Binaries'
        note = ''
        try:
            if on:
                if rec.get('plugin'):
                    return {'note': ''}
                path, was_on = self.own_locate(rec)
                if not path:
                    raise ModError('The file is not in the Binaries folder. Install the mod again first.')
                folder = re.sub(r'[<>:"/\\|?*]', '', rec['name']).strip(' .') + ' (plugin)'
                file = re.sub(r'[^A-Za-z0-9]+', '', rec['name']) + '.dll'
                dest = self.mods_dir / folder
                if dest.exists() and not (dest / file).exists() and not (dest / (file + helpers.OFF)).exists():
                    raise ModError('A folder called "%s" already exists in MODS. Rename or remove it first.' % folder)
                dest.mkdir(parents=True, exist_ok=True)
                shutil.move(str(path), str(dest / (file + ('' if was_on else helpers.OFF))))
                rec['plugin'] = {'folder': folder, 'file': file}
                noza, noza_on = helpers.locate(self.game, 'nozavolochen')
                if noza and not noza_on and not (binaries / helpers.NOZA['file']).exists():
                    helpers.set_on(self.game, 'nozavolochen', True)   # the file name is free now, so both can run
                    note = 'Nozavolochen was switched on too.'
            else:
                if not rec.get('plugin'):
                    return {'note': ''}
                path, was_on = self.own_locate(rec)
                taken = (binaries / rec['file']).exists()
                target = binaries / (rec['file'] + ('' if was_on and not taken else helpers.OFF_OWN))
                if path:
                    if target.exists():
                        raise ModError('A switched-off copy of %s is already in Binaries. Delete it first.' % rec['file'])
                    shutil.move(str(path), str(target))
                    if was_on and taken:
                        note = 'Another helper already uses the file name %s, so this one is back in Binaries switched OFF. Choose which one runs in Helper programs.' % rec['file']
                folder = self.mods_dir / rec['plugin']['folder']
                try:
                    folder.rmdir()
                except OSError:
                    pass
                rec.pop('plugin')
        except OSError as e:
            raise ModError('Could not move the file: %s' % e)
        reg[kind[4:].lower()] = rec
        self.save_json('native.json', reg)
        self.last = None
        return {'note': note}

    def helper_switch(self, kind, on):
        """Switch a helper on or off. Two helpers that need the same file name cannot both be on: the other one goes off."""
        self.require_closed()
        note = ''
        try:
            if kind.startswith('own:'):
                rec = self.own_rec(kind)
                path, now = self.own_locate(rec) if rec else (None, False)
                if not path:
                    raise ModError('I could not find the file.')
                if bool(on) != now:
                    if rec.get('plugin'):
                        path.rename(path.with_name(path.name + '.off') if now else path.with_name(path.name[:-4]))
                    elif on:
                        note = self.free_name(rec['file'], kind)
                        path.rename(path.with_name(rec['file']))
                    else:
                        path.rename(path.with_name(rec['file'] + helpers.OFF_OWN))
            else:
                path, now = helpers.locate(self.game, kind)
                if path and on and not now:
                    note = self.free_name(path.name[:-len(helpers.OFF)], kind)
                helpers.set_on(self.game, kind, bool(on))
        except OSError as e:
            raise ModError('Could not switch it %s: %s' % ('on' if on else 'off', e))
        self.last = None
        return {'note': note}

    def helper_remove(self, kind):
        self.require_closed()
        if kind.startswith('own:') and self.own_rec(kind):
            rec = self.own_rec(kind)
            path, _ = self.own_locate(rec)
            if path:
                keep = self.data / 'removed' / 'helpers' / (kind.replace(':', '_') + '_' + time.strftime('%Y%m%d_%H%M%S'))
                keep.mkdir(parents=True, exist_ok=True)
                shutil.move(str(path), str(keep / path.name))
            if rec.get('plugin'):
                try:
                    (self.mods_dir / rec['plugin']['folder']).rmdir()
                except OSError:
                    pass
            reg = self.load_json('native.json', {})
            reg.pop(kind[4:].lower(), None)
            self.save_json('native.json', reg)
            self.last = None
            return
        try:
            helpers.remove(self.game, kind, self.data / 'removed' / 'helpers' / (kind + '_' + time.strftime('%Y%m%d_%H%M%S')))
        except OSError as e:
            raise ModError('Could not delete it: %s' % e)
        self.last = None

    def extract_other(self, archive, out, ext):
        """.rar and .7z: use 7-Zip or WinRAR if they are installed, else the tar program that comes with Windows."""
        pf = [os.environ.get('ProgramFiles', r'C:\Program Files'), os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')]
        flags = 0x08000000 if os.name == 'nt' else 0
        tries = []
        for exe in [os.path.join(d, r'7-Zip\7z.exe') for d in pf] + [shutil.which('7z') or '']:
            if exe and os.path.isfile(exe):
                tries.append([exe, 'x', '-y', '-p-', '-o' + str(out), str(archive)])
        if ext == '.rar':
            for exe in [os.path.join(d, r'WinRAR\UnRAR.exe') for d in pf] + [os.path.join(d, r'WinRAR\Rar.exe') for d in pf]:
                if os.path.isfile(exe):
                    tries.append([exe, 'x', '-y', '-p-', '-idq', str(archive), str(out) + os.sep])
        tar = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'tar.exe')
        if os.path.isfile(tar):
            tries.append([tar, '-xf', str(archive), '-C', str(out)])
        if not tries:
            raise ModError('To install .rar or .7z files I need 7-Zip or WinRAR. Install one of them, or use a .zip file.')
        for cmd in tries:
            try:
                if subprocess.run(cmd, capture_output=True, timeout=300, creationflags=flags).returncode == 0:
                    return
            except (OSError, subprocess.SubprocessError):
                pass
        raise ModError('I could not open this file. It may be damaged, password protected, or still being downloaded. '
                       'Wait until the download is done and try again, or download it again.')

    def install_core(self, dll, filename, kind='ghaziao'):
        """A known helper is a single .dll that goes next to NMS.exe, not in the MODS folder."""
        self.require_closed()
        name = helpers._names(kind)[0]
        pretty = helpers.status(self.game, kind)['name']
        target = self.game / 'Binaries' / name
        if not target.parent.is_dir():
            raise ModError("I could not find the game's Binaries folder.")
        off = target.with_name(target.name + helpers.OFF)
        stale = off if off.is_file() and any(m in helpers._read(off) for m in helpers._marks(kind)) else None
        note = ''
        if target.is_file() and not any(m in helpers._read(target) for m in helpers._marks(kind)):
            rec = self.load_json('native.json', {}).get(name.lower())
            if rec and not rec.get('plugin') and (not rec.get('sha') or helpers.sha(target) == rec['sha']):
                target = target.with_name(name + helpers.OFF)          # the mod's own file keeps running; this one waits, switched off
                note = '%s already uses the file name %s, so %s was installed switched OFF. Switch it on in Helper programs when you want it (the other one then turns off).' % (rec['name'], name, pretty)
            else:
                raise ModError('%s needs the file name %s in the Binaries folder, but another program or mod already uses it. '
                               'Only one can use that name. I did not change anything.' % (pretty, name))
        try:
            if stale and stale != target:
                stale.unlink()                 # the older copy that was switched off; the new one replaces it
            shutil.copy2(str(dll), str(target))
        except OSError as e:
            raise ModError('Could not copy %s into the Binaries folder: %s' % (name, e))
        info = self.file_info(filename)
        self.set_meta(pretty.upper() + ' (BINARIES)', {'version': info['version'], 'nexus': info['nexus'], 'source': filename,
                                                 'stamp': info.get('stamp', 0), 'base': squash(info['name']),
                                                 'installed': time.strftime('%Y-%m-%d')})
        return {'installed': ['%s (file %s in Binaries)' % (pretty, name)], 'mods': [], 'note': note}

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

    def installed_meta(self):
        """Saved details of the mods and helpers that are still installed (removed ones leave old entries behind)."""
        if not self.game:
            return []
        present = {p.name.upper() for p in self.mods_dir.iterdir() if p.is_dir()} if self.mods_dir.is_dir() else set()
        meta = []
        for key, m in self.load_json('meta.json', {}).items():
            if key.endswith(' (BINARIES)'):
                kind = {'GHAZIAO CORE': 'ghaziao', 'NOZAVOLOCHEN': 'nozavolochen'}.get(key[:-len(' (BINARIES)')])
                st = helpers.status(self.game, kind) if kind else None
                if st and (st['installed'] or st.get('off')):
                    meta.append(m)
            elif key in present:
                meta.append(m)
        return meta

    def downloads(self):
        meta = self.installed_meta()
        used = {m.get('source') for m in meta}
        have = {(m.get('nexus'), m.get('base')) for m in meta if m.get('nexus')}
        out = []
        for rel, p, st in self.archives():
            info = self.file_info(p.name)
            done = p.name in used or (info['nexus'], squash(info['name'])) in have
            if not hasattr(self, 'states'):
                self.states = {}
            out.append(dict(info, file=rel, size=st.st_size, time=st.st_mtime, installed=done,
                            state=archive_state(p, st, self.states)))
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
            names = zip_names(path) if (archive_kind(path) or path.suffix.lower().lstrip('.')) == 'zip' else seven_names(path)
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
        reg = self.load_json('native.json', {})          # a helper file that came with this mod remembers its folder name
        if any(mid in r.get('mods', []) for r in reg.values()):
            for r in reg.values():
                r['mods'] = [nid if x == mid else x for x in r.get('mods', [])]
            self.save_json('native.json', reg)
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

    def replace_update(self, src, update):
        mid = update['id']
        target = self.mod_folder(mid)
        meta = self.load_json('meta.json', {})
        previous = meta.get(mid, {})
        if previous.get('paused') or str(previous.get('nexus')) != str(update['mod']):
            raise ModError('Mod link or update preference changed.')
        if target.is_symlink() or getattr(target, 'is_junction', lambda: False)():
            raise ModError('Linked folders require manual updates.')
        for p in target.rglob('*'):
            if p.is_symlink() or getattr(p, 'is_junction', lambda: False)() or p.suffix.lower() in PROGRAMS + ('.hidden',):
                raise ModError('Hidden files, links or plugins require manual review.')
        # Keep the original folder name so the game settings and groups still refer to it.
        slot = time.strftime('%Y%m%d-%H%M%S') + '-' + str(time.time_ns())
        backup = self.data / 'copies' / slot / target.name
        with tempfile.TemporaryDirectory(dir=self.mods_dir.parent, prefix='.ga-update-') as tmp:
            staged = Path(tmp) / 'new'
            old = Path(tmp) / 'old'
            shutil.copytree(src, staged)
            try:
                shutil.copytree(target, backup)
                self.save_json(slot + '.backup.json', {'id': mid, 'meta': previous})
            except Exception:
                shutil.rmtree(backup.parent, ignore_errors=True)
                raise
            self.require_closed()
            target.rename(old)
            try:
                staged.rename(target)
                meta[mid] = dict(previous, version=update['version'], stamp=update['stamp'],
                                 source=update['filename'], installed=time.strftime('%Y-%m-%d'))
                self.save_json('meta.json', meta)
            except Exception:
                if target.exists():
                    target.rename(staged)
                old.rename(target)
                raise
        return {'installed': [target.name]}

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
        record = self.load_json(Path(slot).name + '.backup.json', {})
        if record.get('id') == src.name.upper():
            meta = self.load_json('meta.json', {})
            meta[record['id']] = dict(record['meta'], paused=True)
            self.save_json('meta.json', meta)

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
