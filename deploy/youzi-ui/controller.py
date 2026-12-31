#!/usr/bin/env python3
"""Deploy only static UI files matched to the installed, healthy application."""
import argparse
import datetime as dt
import fcntl
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

from bundle import BASE, REPO, PREFIX, FILENAME, REV, digest, need, validate

HOME = Path('/opt/youzi-ui')
DATA = HOME / 'state'
BACKEND = Path('/opt/zeabur-migration/autodeploy')
MAINTENANCE = Path('/var/www/zeabur-public/sub2api-maintenance')
LOCK = Path('/run/sub2api-autodeploy.lock')
CONF = Path('/etc/nginx/snippets/youzi-user-web-v1.conf')
SITE = Path('/etc/nginx/sites-available/zeabur-migration.conf')
PUBLIC = Path('/var/www/youzi-web/youzi-ui/v1')
HOST = 'ai.bayunzi.shop'
STOCK = 'stock'
ADMIN_ROUTES = (
    'admin', 'admin/dashboard', 'admin/ops', 'admin/audit-logs', 'admin/users',
    'admin/groups', 'admin/channels', 'admin/channels/pricing', 'admin/channels/monitor',
    'admin/subscriptions', 'admin/accounts', 'admin/plugins', 'admin/announcements',
    'admin/proxies', 'admin/redeem', 'admin/promo-codes', 'admin/settings',
    'admin/risk-control', 'admin/prompt-audit', 'admin/usage', 'admin/affiliates',
    'admin/affiliates/invites', 'admin/affiliates/rebates', 'admin/affiliates/transfers',
    'admin/orders/dashboard', 'admin/orders', 'admin/orders/plans'
)
ADMIN_MARK = '# Youzi console v1\n'

# Two approved interfaces share the original 0.2.33 backend. Keep their
# configuration IDs distinct so rollback restores the preceding custom UI.
LAYOUT = 'layout-' + BASE
BOOT_HASH = 'cf1cb35feae6a9016a7dec92575c178178c1d636ee4fe2537f9ba2f0d59b07c2'
ORIGINAL = DATA / 'baseline.conf'
STATE = DATA / 'state.json'
PENDING = DATA / 'transition.json'
MAX = 32*1024**2


def log(*parts):
    print(dt.datetime.now(dt.timezone.utc).isoformat(), *parts, flush=True)


def atomic(path, data, mode=0o600):
    need(not path.is_symlink(), 'Refuse symlink')
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(data)
            os.fchmod(stream.fileno(), mode)
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def write(path, obj):
    atomic(path, (json.dumps(obj, indent=2, sort_keys=True) + '\n').encode())


def read(path):
    return json.loads(path.read_bytes())


def run(*args):
    return subprocess.check_output(args, timeout=24, stderr=subprocess.PIPE).decode().strip()


def backend():
    state = read(BACKEND / 'state.json')
    output = run('docker', 'inspect', '-f',
                 '{{index .Config.Labels "org.opencontainers.image.revision"}} {{.State.Running}} {{.Image}}',
                 'zeabur-migration-sub2api-1')
    rev, running, image = output.split()
    need(REV.fullmatch(rev) and running == 'true' and rev == state.get('deployed_revision')
         and image == state.get('deployed_image_id'), 'Backend image/state do not agree')
    return rev


def get(path):
    # Connect to the local Nginx virtual host with SNI and certificate verification.
    data = run('curl', '--silent', '--show-error', '--max-time', '9', '--noproxy', '*',
               '--resolve', HOST + ':443:127.0.0.1', '-w', '\n%{http_code}', 'https://'+HOST+path)
    body, status = data.rsplit('\n', 1)
    return int(status), body


def check(entry=None):
    need(get('/health')[0] == 200, 'Backend is not healthy')
    console = bool(entry and CONF.read_text().startswith(ADMIN_MARK))
    for url in ('/home', '/login', '/keys', '/usage', '/purchase', '/dashboard',
                '/admin/dashboard', '/admin/users', '/admin/accounts', '/admin/usage', '/admin/settings'):
        status, html = get(url)
        custom = entry and (console or not url.startswith('/admin/'))
        want = PREFIX + entry if custom else '/assets/'
        need(status == 200 and 'window.__APP_CONFIG__' in html and
             html.count('<script type="module" crossorigin src="') == 1 and
             '<script type="module" crossorigin src="' + want in html, 'Unexpected HTML at ' + url)
        if not custom:
            need(PREFIX not in html, 'Unexpected custom script at '+url)
        if url in ('/home', '/admin/dashboard'):
            match = re.search(r'<script type="module" crossorigin src="(/(?:assets|youzi-ui/v1)/[\w.-]+\.js)"', html)
            need(match, 'No entry module')
            status, js = get(match[1])
            need(status == 200 and len(js) > 1000 and not js.startswith('<'), 'Module unavailable')
    status, settings = get('/api/v1/settings/public')
    need(status == 200 and json.loads(settings).get('code') == 0, 'Public settings check failed')
    for url in ('/api/v1/keys', '/v1/models', '/api/v1/admin/users'):
        need(get(url)[0] in (401, 403), 'Unexpected anonymous response at ' + url)


def baseline():
    data = ORIGINAL.read_bytes()
    need(digest(data) == BOOT_HASH, 'Baseline file changed')
    return data


def render(meta):
    template = baseline().decode()
    if meta is None:
        # Keep immutable assets usable for browser tabs already open.
        return template.split('location ~', 1)[0].encode()
    validate(meta, meta["revision"])
    if meta.get('scope') == 'console-v1':
        needle = 'location ~ ^/(?:'
        need(template.count(needle)==1, 'Unexpected route matcher')
        template = ADMIN_MARK + template.replace(needle, needle+'|'.join(ADMIN_ROUTES)+'|',1)
    links = ''.join('<link rel="'+kind+'" crossorigin href="'+PREFIX+file+'">'
                    for key, kind in (('preload', 'modulepreload'), ('styles', 'stylesheet'))
                    for file in meta[key])
    lines = template.splitlines(keepends=True)
    pos, = [i for i, line in enumerate(lines) if line.startswith("    sub_filter '<script ")]
    lines[pos] = ("    sub_filter '<script type=\"module\" crossorigin src=\"/assets/' '"
                  + links + '<script type="module" crossorigin src="' + PREFIX + meta['entry']
                  + '" data-original-src="/assets/\';\n')
    need('sub2api-maintenance' in template, 'Missing maintenance guard')
    return ''.join(lines).encode()


def archive_files(blob, meta, sha):
    validate(meta, sha)
    need(len(blob) == meta['size'] and digest(blob) == meta['sha256'], 'Archive mismatch')
    result = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode='r|gz') as archive:
        for item in archive:
            total += item.size
            need(item.isfile() and FILENAME.fullmatch(item.name) and item.name in meta["files"]
                 and item.name not in result and 0 < item.size < 8*1024**2
                 and total < 96*1024**2, 'Unsafe or unexpected file')
            data = archive.extractfile(item).read()
            need(digest(data) == meta["files"][item.name], 'Static file checksum mismatch')
            result[item.name] = data
    need(result.keys() == meta["files"].keys(), 'Missing files')
    return result


def fetch(url, maximum):
    req = urllib.request.Request(url, headers={'User-Agent': 'youzi-ui-updater'})
    with urllib.request.urlopen(req, timeout=24) as response:
        need(response.geturl().startswith('https://'), 'Expected HTTPS download')
        b = response.read(maximum+1)
        need(len(b) <= maximum, 'Release too large')
        return b


def download(sha):
    need(REV.fullmatch(sha), 'Bad revision')
    tag = 'youzi-web-' + sha
    try:
        release = json.loads(fetch('https://api.github.com/repos/'+REPO+'/releases/tags/'+tag, 512*1024))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    need(not release['draft'] and release['target_commitish'] == sha and release['tag_name'] == tag,
         'Unrelated release')
    files = {item['name']:item for item in release['assets']}

    def asset(name, limit):
        item = files[name]
        url = 'https://github.com/'+REPO+'/releases/download/'+tag+'/'+name
        need(item['browser_download_url'] == url and 0 < item['size'] <= limit, 'Unexpected release asset')
        value = fetch(url, limit)
        need(len(value) == item['size'], 'Wrong download size')
        if item.get('digest'):
            need(item['digest'] == 'sha256:'+digest(value), 'GitHub digest mismatch')
        return value
    meta = json.loads(asset('web.json', 512*1024))
    validate(meta, sha)
    return meta, archive_files(asset('assets.tar.gz', MAX), meta, sha)


def stage(meta, files, *, side_by_side=False):
    need(PUBLIC.resolve() == PUBLIC and PUBLIC.is_dir() and not PUBLIC.stat().st_mode & 0o022,
         'Unexpected public directory')
    for name, content in files.items():
        dest = PUBLIC / name
        need(FILENAME.fullmatch(name) and not dest.is_symlink(), 'Bad asset path')
        if dest.exists():
            need(digest(dest.read_bytes()) == meta["files"][name], 'Existing asset collision')
        else:
            atomic(dest, content, 0o644)
    name = ('console-' if meta.get('scope')=='console-v1' else '') + meta['revision']
    if side_by_side:
        validate(meta, meta['revision'])
        need(meta.get('scope') == 'console-v1', 'Expected a console release')
        name += '-' + meta['sha256'][:16]
    write(DATA / (name+'.json'), meta)
    if side_by_side:
        config_for(name)
        write(DATA / ('preferred-'+meta['revision']+'.json'), name)


def compatible(revision, sha):
    return (revision in (STOCK, sha, 'console-'+sha) or (revision == LAYOUT and sha == BASE)
            or bool(re.fullmatch('console-'+re.escape(sha)+'-[0-9a-f]{16}',revision or '')))


def desired(sha):
    selection = DATA / ('preferred-'+sha+'.json')
    if selection.is_file():
        selected = read(selection)
        need(re.fullmatch('console-'+re.escape(sha)+'-[0-9a-f]{16}',selected), 'Wrong UI selection')
        return selected
    if (DATA / ('console-'+sha+'.json')).is_file():
        return 'console-'+sha
    if sha == BASE and (DATA / (BASE+'.json')).exists():
        return LAYOUT
    return sha


def config_for(revision):
    if revision == STOCK:
        return render(None), None
    if revision == BASE:
        b = baseline()
        return b, re.search(rb'<script type="module" crossorigin src="/youzi-ui/v1/([\w.-]+.js)"', b)[1].decode()
    if revision == LAYOUT:
        revision = BASE
    sha, sep, build = revision.removeprefix('console-').partition('-')
    need(REV.fullmatch(sha) and compatible(revision,sha), 'Bad deployment ID')
    meta = read(DATA / (revision+'.json'))
    validate(meta, sha)
    need(not sep or build == meta['sha256'][:16], 'Wrong UI build')
    need(revision.startswith('console-') == (meta.get('scope')=='console-v1'), 'UI scope mismatch')
    for n, h in meta['files'].items():
        f = PUBLIC / n
        need(not f.is_symlink() and digest(f.read_bytes()) == h, 'Stored resource changed')
    return render(meta), meta['entry']


def reload_nginx():
    run('nginx', '-t')
    run('systemctl', 'reload', 'nginx')
    time.sleep(0.65)


def ensure_owned(state):
    need(not CONF.is_symlink() and digest(CONF.read_bytes()) == state['config_sha256']
         and SITE.read_text().count('include '+str(CONF)+';') == 1, 'Nginx configuration drift. Review before changing it.')


def rollback_pending(sha):
    tx = read(PENDING)
    before = tx['before']
    target = before['active'] if compatible(before['active'], sha) else STOCK
    need(digest(CONF.read_bytes()) in (before['config_sha256'], tx['planned'], digest(render(None))),
         'Unrecognized Nginx edit during recovery')
    for revision in dict.fromkeys((target, STOCK)):
        try:
            body, entry = config_for(revision)
            atomic(CONF, body, 0o644)
            reload_nginx()
            check(entry)
            before.update(active=revision, config_sha256=digest(body), failed=tx['target'])
            write(STATE, before)
            PENDING.unlink(missing_ok=True)
            log('Recovered to', revision)
            return
        except Exception:
            if revision == STOCK:
                raise


def switch(sha, target, state):
    need(compatible(target, sha), 'Refusing a cross-version switch')
    ensure_owned(state)
    settings, entry = config_for(target)
    need(backend() == sha and not MAINTENANCE.exists(), 'Backend changed or in maintenance')
    if state['active'] == target:
        check(entry)
        return
    tx = {'before':state.copy(), 'planned':digest(settings), 'target':target}
    write(PENDING, tx)
    try:
        atomic(CONF, settings, 0o644)
        reload_nginx()
        check(entry)
        need(backend() == sha, 'Application changed during checks')
        state.update(previous=state['active'], active=target, config_sha256=digest(settings), failures=0)
        state.pop('failed', None)
        write(STATE, state)
        PENDING.unlink()
        log('Activated', target, 'for', sha)
    except BaseException:
        rollback_pending(sha)
        raise


def enroll():
    need(not STATE.exists() and not PENDING.exists(), 'Already configured')
    need(backend() == BASE and digest(CONF.read_bytes()) == BOOT_HASH, 'Review existing deployment')
    atomic(ORIGINAL, CONF.read_bytes())
    body, entry = config_for(BASE)
    state = dict(active=BASE, previous=STOCK, config_sha256=digest(body), failures=0)
    ensure_owned(state)
    check(entry)
    write(STATE, state)
    log('Verified existing UI. No change to public routing.')


def watch(sha, state):
    if not compatible(state['active'], sha):
        switch(sha, STOCK, state)
    if state.get('hold'):
        return
    candidate = desired(sha)
    if state['active'] == candidate:
        try:
            _, entry = config_for(candidate)
            check(entry)
        except Exception:
            state['failures'] = state.get('failures', 0)+1
            write(STATE, state)
            if state['failures'] >= 2:
                need(get('/health')[0] == 200, 'Backend unavailable, retaining current config')
                state['hold'] = True
                switch(sha, STOCK, state)
            raise
        if state.get('failures'):
            state['failures'] = 0
            write(STATE, state)
        return
    if state.get('failed') == candidate:
        log('Candidate quarantined', candidate)
        return
    if candidate == sha and sha != BASE and not (DATA / (sha+'.json')).exists():
        bundle = download(sha)
        if bundle is None:
            log('Awaiting tested UI for', sha, 'on stock UI')
            return
        stage(*bundle)
        candidate = desired(sha)
    switch(sha, candidate, state)


def control(cmd):
    if cmd == 'enroll':
        enroll()
        return
    state = read(STATE)
    sha = backend()
    if cmd == 'status':
        print(json.dumps(dict(backend=sha, pending=PENDING.exists(), **state), indent=2))
        return
    if MAINTENANCE.exists() or (BACKEND/'transaction.json').exists():
        if cmd == 'sync':
            log('Application transaction in progress')
            return
        raise RuntimeError('Backend maintenance in progress')
    if PENDING.exists():
        rollback_pending(sha)
        state = read(STATE)
    ensure_owned(state)
    if cmd == 'check':
        need(compatible(state['active'], sha), 'Version mismatch')
        check(config_for(state['active'])[1])
        log('Origin checks passed', state['active'])
    elif cmd == 'prepare':
        # Called under the backend deployment lock, before any backend mutation.
        switch(sha, STOCK, state)
    elif cmd in ('stock','rollback'):
        target = state.get('previous') if cmd == 'rollback' else STOCK
        if not compatible(target, sha):
            target = STOCK
        state['hold'] = True
        switch(sha, target, state)
        write(STATE,state)
    elif cmd in ('resume','sync'):
        if cmd == 'resume':
            state.pop('hold',None)
            state.pop('failed',None)
            write(STATE,state)
        watch(sha,state)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('cmd', choices=('enroll','check','status','stock','rollback','resume','sync'))
    cmd = parser.parse_args().cmd
    with LOCK.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if cmd == 'sync':
                log('Deployment lock busy; deferring.')
                return
            raise
        control(cmd)


if __name__ == '__main__':
    os.umask(0o077)
    try:
        main()
    except Exception as exc:
        log(type(exc).__name__, str(exc)[:280])
        sys.exit(1)
