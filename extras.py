"""Game update guard, setup sharing and the problem report."""
import json
import os
import platform
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import engine
import game as nmsgame
import helpers

SETUP_KIND = 'nms-mod-setup'


# ---------- game update guard ----------
def _game(m):
    cache = m.load_json('gamecache.json', {})
    out = nmsgame.info(m.game, cache)
    m.save_json('gamecache.json', cache)
    build = out['version'] or ('%d-%d' % (out['exeSize'], int(out['exeDate'])) if out['exeSize'] else '')
    return out, build, cache


def guard_state(m):
    info, build, cache = _game(m)
    g = m.load_json('guard.json', {})
    if not build:
        return {'build': '', 'updated': False, 'at': 0, 'from': '', 'off': g.get('off', [])}
    if not g.get('ok'):
        g['ok'] = cache.get('seen') or build        # an older version of the manager may have seen an earlier game
        m.save_json('guard.json', g)
    updated = g['ok'] != build
    return {'build': build, 'updated': updated, 'from': g['ok'] if updated else '', 'at': info['exeDate'],
            'off': g.get('off', [])}


def _switch(m, ids, value):
    scan = m.scan()
    changed = [x['id'] for x in scan['mods'] if x['id'] in ids and x['enabled'] != value]
    if changed:
        order = [{'name': x['id'], 'enabled': value if x['id'] in changed else x['enabled']} for x in scan['mods']]
        m.apply(order, scan['disableAll'], scan['stamp'])
    return changed


def guard_off(m):
    """Switch every mod off, remembering which ones were on."""
    changed = _switch(m, {x['id'] for x in m.scan()['mods']}, False)
    g = m.load_json('guard.json', {})
    g['off'] = sorted(set(g.get('off', [])) | set(changed))
    m.save_json('guard.json', g)
    return {'changed': changed}


def guard_restore(m):
    g = m.load_json('guard.json', {})
    changed = _switch(m, set(g.get('off', [])), True)
    g['off'] = []
    m.save_json('guard.json', g)
    return {'changed': changed}


def guard_ok(m):
    g = m.load_json('guard.json', {})
    g['ok'] = _game(m)[1] or g.get('ok', '')
    m.save_json('guard.json', g)


# ---------- share a setup ----------
def export_setup(m, order, version):
    """order = [{name, enabled}] as shown on screen. No paths, notes or account details go in the file."""
    scan = m.scan()
    mods = {x['id']: x for x in scan['mods']}
    out = []
    for o in order:
        x = mods.get(o['name'])
        if x:
            out.append({'folder': x['folder'], 'enabled': bool(o['enabled']), 'version': x['version'],
                        'nexus': x['nexus']})
    return {'kind': SETUP_KIND, 'format': 1, 'made': time.strftime('%Y-%m-%d'), 'manager': version,
            'gameBuild': _game(m)[1], 'mods': out}


def read_setup(text):
    """Check a file someone else made. Only plain, short values are taken from it."""
    if len(text) > 2000000:
        raise engine.ModError('That file is too big to be a setup file.')
    try:
        data = json.loads(text.lstrip('﻿'))
        if data.get('kind') != SETUP_KIND or not isinstance(data['mods'], list):
            raise ValueError
        mods, seen = [], set()
        for x in data['mods'][:3000]:
            folder = re.sub(r'[\x00-\x1f<>:"/\\|?*]', '', str(x['folder'])).strip()[:150]
            if not folder or folder.upper() in seen:
                continue
            seen.add(folder.upper())
            number = str(x.get('nexus') or '')
            mods.append({'folder': folder, 'enabled': bool(x.get('enabled', True)),
                         'version': str(x.get('version') or '')[:30],
                         'nexus': number if re.fullmatch(r'[0-9]{1,7}', number) else ''})
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise engine.ModError('That is not a setup file made by this manager.')
    if not mods:
        raise engine.ModError('That setup file has no mods in it.')
    return {'made': str(data.get('made', ''))[:20], 'gameBuild': str(data.get('gameBuild', ''))[:40], 'mods': mods}


def compare_setup(m, text):
    setup = read_setup(text)
    mine = m.scan()['mods']
    by_id = {x['id']: x for x in mine}
    used = set()
    for s in setup['mods']:
        x = by_id.get(s['folder'].upper())
        s['mine'] = x
        if x:
            used.add(x['id'])
    for s in setup['mods']:      # renamed folders: match by Nexus number, only when there is no doubt
        if s['mine'] or not s['nexus']:
            continue
        have = [x for x in mine if x['nexus'] == s['nexus'] and x['id'] not in used]
        want = [o for o in setup['mods'] if o['nexus'] == s['nexus'] and not o['mine']]
        if len(have) == 1 and len(want) == 1:
            s['mine'] = have[0]
            used.add(have[0]['id'])
    for s in setup['mods']:
        x = s.pop('mine')
        s['id'] = x['id'] if x else ''
        s['myVersion'] = x['version'] if x else ''
        s['state'] = 'missing' if not x else \
            'version' if s['version'] and x['version'] and s['version'] != x['version'] else 'have'
    setup['extra'] = [x['id'] for x in mine if x['id'] not in used]
    setup['myBuild'] = _game(m)[1]
    return setup


# ---------- problem report ----------
def scrub(text):
    """Take out names, home folders, e-mail addresses and anything that looks like a key."""
    text = re.sub(r'(?i)\b(key|apikey|api_key|token|user_id|expires|md5)(["\']?\s*[=:]\s*["\']?)[^&\s"\']+', r'\1\2***', text)
    text = re.sub(r'(?i)nxm://\S+', 'nxm://***', text)
    text = re.sub(r'(http://127\.0\.0\.1:\d+[^\s#]*)#\S+', r'\1#***', text)
    text = re.sub(r'[\w.+-]+@[\w-]+\.[\w.]+', '***@***', text)
    text = re.sub(r'(?i)([A-Z]:[\\/]+Users[\\/]+)[^\\/\r\n"\']+', r'\1***', text)
    text = re.sub(r'\b7656119\d{10}\b', '***', text)
    home = str(Path.home())
    if len(home) > 3:
        text = text.replace(home, '~')
    for name in (os.environ.get('USERNAME'), os.environ.get('COMPUTERNAME'), platform.node()):
        if name and len(name) >= 3 and name.lower() not in ('user', 'admin', 'root'):
            text = re.sub(r'(?<![A-Za-z0-9])%s(?![A-Za-z0-9])' % re.escape(name), '***', text, flags=re.I)
    return text


def _tail(path, limit=150000):
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - limit))
            return f.read().decode('utf-8', 'replace')
    except OSError:
        return ''


def windows_crashes():
    """What Windows itself noted about recent No Man's Sky crashes."""
    if os.name != 'nt':
        return ''
    query = "*[System[(EventID=1000 or EventID=1002)]]"
    try:
        r = subprocess.run(['wevtutil', 'qe', 'Application', '/q:' + query, '/c:200', '/rd:true', '/f:text'],
                           capture_output=True, timeout=25, creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired):
        return 'Windows did not answer.'
    blocks = re.split(r'(?m)^(?=Event\[\d+\])', r.stdout.decode('utf-8', 'replace'))
    mine = [b for b in blocks if 'nms.exe' in b.lower()][:10]
    mine = [re.sub(r'(?m)^\s*(Computer|User|User Name):.*\r?\n', '', b) for b in mine]
    return ''.join(mine) or 'No No Man\'s Sky crashes found in the latest Windows entries.'


def report(m, version, words=''):
    scan = m.scan()
    info = nmsgame.info(m.game, m.load_json('gamecache.json', {}))
    day = lambda t: time.strftime('%Y-%m-%d %H:%M', time.localtime(t)) if t else '-'
    L = ['GA Mod Manager problem report', 'Made: ' + day(time.time()), 'Manager version: ' + version,
         'System: %s, Python %s' % (platform.platform(), sys.version.split()[0]), '',
         'WHAT HAPPENED (written by the player)', words.strip()[:4000] or '(nothing written)', '',
         'GAME', 'Folder: ' + info['path'], 'Store: ' + info['store'], 'Build: ' + (info['version'] or 'not readable'),
         'Last game update: ' + day(info['exeDate']),
         'Program files in Binaries: ' + (', '.join(info['helpers']) or 'none'),
         'All mods switched off: %s' % ('yes' if scan['disableAll'] else 'no'),
         'Game running now: %s' % ('yes' if scan['running'] else 'no'), '',
         'MODS (top wins): %d' % len(scan['mods'])]
    for i, x in enumerate(scan['mods'], 1):
        L.append('%3d. [%s] %s | v%s | Nexus %s | %d files | released %s' % (
            i, 'on ' if x['enabled'] else 'off', x['folder'], x['version'] or '?', x['nexus'] or '-', x['fileCount'],
            day(x['stamp'])))
    L += ['', 'WARNINGS']
    L += ['- %s%s: %s %s' % ('[%s] ' % x['level'], x['mod'] or 'general', x['title'], x['detail'])
          for x in scan['issues']] or ['none']
    L += ['', 'CLASHES BETWEEN MODS THAT ARE ON']
    on = {x['id'] for x in scan['mods'] if x['enabled']}
    found = []
    for p in scan['pairs']:
        bad = [f['path'] for f in p['files'] if f['type'] in ('clash', 'replace')]
        if bad and p['a'] in on and p['b'] in on:
            found.append('- %s + %s: %s' % (p['a'], p['b'], ', '.join(bad[:6])))
    L += found or ['none']
    L += ['', 'HELPER PROGRAMS']
    L += ['- %s: %s %s' % (h['name'], 'installed' if h['installed'] else 'switched off' if h.get('off') else 'missing', h['version'])
          for h in scan['helpers']] or ['none needed']

    files = {'report.txt': '\r\n'.join(L)}
    binaries = m.game / 'Binaries'
    try:
        files['binaries.txt'] = '\r\n'.join('%s  %d bytes  %s' % (p.name, p.stat().st_size, day(p.stat().st_mtime))
                                            for p in sorted(binaries.iterdir()) if p.is_file())
    except OSError:
        pass
    for name, path in (('GCMODSETTINGS.MXML', m.settings),
                       ('nozavolochen.log', binaries / 'nozavolochen' / 'nozavolochen.log'),
                       ('download-window.log', m.data / 'popup.log')):
        text = _tail(path)
        if text:
            files[name] = text
    crashes = windows_crashes()
    if crashes:
        files['windows-crashes.txt'] = crashes

    folder = m.data.parent / 'reports'
    folder.mkdir(exist_ok=True)
    target = folder / ('GAMM_report_%s.zip' % time.strftime('%Y%m%d_%H%M%S'))
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, scrub(text))
    return {'file': str(target), 'name': target.name, 'inside': list(files)}
