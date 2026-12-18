"""Tells you when a newer GA Mod Manager is on GitHub, and fetches its setup file when you ask."""
import hashlib
import json
import os
import re
import urllib.error
import urllib.request

from engine import ModError

REPO = 'gassemalkier/GA-Mod-Manager'
API = os.environ.get('GAMM_UPDATE_API', 'https://api.github.com')
SITE = os.environ.get('GAMM_UPDATE_SITE', 'https://github.com')
PAGE = SITE + '/' + REPO + '/releases'
FILES = SITE + '/' + REPO + '/releases/download/'
SETUP = re.compile(r'^GA[ ._-]Mod[ ._-]Manager[A-Za-z0-9 ._-]*Setup\.exe$', re.I)
MAX_SIZE = 400 * 1024 ** 2


def _get(url, version, timeout):
    return urllib.request.urlopen(urllib.request.Request(url, headers={
        'User-Agent': 'GAModManager/' + version, 'Accept': 'application/vnd.github+json'}), timeout=timeout)


def number(tag):
    """"v1.2" -> (1, 2, 0). None for anything else."""
    found = re.fullmatch(r'\s*v?(\d{1,4}(?:\.\d{1,4}){0,2})\s*', str(tag), re.I)
    if not found:
        return None
    parts = [int(p) for p in found.group(1).split('.')]
    return tuple(parts + [0] * (3 - len(parts)))


def check(version):
    """state: new / current / none (nothing released yet) / offline."""
    try:
        with _get('%s/repos/%s/releases/latest' % (API, REPO), version, 8) as r:
            data = json.loads(r.read(2 * 1024 ** 2))
    except urllib.error.HTTPError as e:
        return {'state': 'none' if e.code == 404 else 'offline'}
    except (OSError, ValueError):
        return {'state': 'offline'}
    latest = number(data.get('tag_name')) if isinstance(data, dict) else None
    if latest is None:
        return {'state': 'none'}
    shown = str(data.get('tag_name')).strip().lstrip('vV')
    if latest <= number(version):
        return {'state': 'current', 'version': shown}
    page = str(data.get('html_url', ''))
    asset = None
    for a in data.get('assets') or []:
        name, url, digest = str(a.get('name', '')), str(a.get('browser_download_url', '')), str(a.get('digest') or '')
        if SETUP.match(name) and url.startswith(FILES) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
            asset = {'name': name, 'url': url, 'size': int(a.get('size') or 0), 'sha256': digest[7:]}
            break
    return {'state': 'new', 'version': shown, 'notes': str(data.get('body') or '')[:4000],
            'page': page if page.startswith(SITE + '/' + REPO + '/') else PAGE, 'asset': asset}


def download(info, folder, version):
    """Fetch the setup file and keep it only if it matches the checksum GitHub lists for it."""
    a = info.get('asset')
    if not a:
        raise ModError('This version has no setup file I can check. Use "See what\'s new" and get it from the page.')
    if not 0 < a['size'] <= MAX_SIZE:
        raise ModError('The setup file has an unexpected size, so it was not downloaded.')
    folder.mkdir(parents=True, exist_ok=True)
    target, part = folder / a['name'].replace(' ', '_'), folder / 'setup.part'
    digest, total = hashlib.sha256(), 0
    try:
        with _get(a['url'], version, 60) as r, open(part, 'wb') as f:
            while True:
                chunk = r.read(1 << 18)
                if not chunk:
                    break
                total += len(chunk)
                if total > a['size']:
                    break
                digest.update(chunk)
                f.write(chunk)
    except OSError:
        raise ModError('The download did not finish. Check your internet and try again.')
    if total != a['size'] or digest.hexdigest() != a['sha256']:
        part.unlink()
        raise ModError('The downloaded file does not match the one on GitHub, so it was thrown away.')
    os.replace(part, target)
    return target
