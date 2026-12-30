"""Exercise the actual overlay on a disposable loopback-only Nginx, without touching production."""
from pathlib import Path
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
import controller as ui


def smoke(directory):
    meta = ui.read(directory / 'web.json')
    sha = meta['revision']
    assets = ui.archive_files((directory / 'assets.tar.gz').read_bytes(), meta, sha)
    template = ui.CONF.read_bytes()
    ui.need(ui.digest(template)==ui.BOOT_HASH, 'Expected production baseline for installation test')
    with tempfile.TemporaryDirectory(dir='/var/tmp',prefix='youzi-check-') as tmp:
        root = Path(tmp)
        root.chmod(0o711)
        ui.DATA = root/'private'
        ui.DATA.mkdir(mode=0o700)
        ui.ORIGINAL = ui.DATA/'original'
        ui.ORIGINAL.write_bytes(template)
        ui.STATE,ui.PENDING = ui.DATA/'state.json',ui.DATA/'transition.json'
        ui.PUBLIC = root/'www/youzi-ui/v1'
        ui.PUBLIC.mkdir(parents=True)
        for p in (root/'www',root/'www/youzi-ui',ui.PUBLIC):
            p.chmod(0o755)
        ui.SITE = root/'server.conf'
        ui.CONF = root/'active.conf'
        ui.backend = lambda:sha
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port = sock.getsockname()[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def get(path):
            request = urllib.request.Request(f'http://127.0.0.1:{port}'+path, headers={'Host':ui.HOST})
            try:
                with opener.open(request,timeout=9) as resp:
                    return resp.status,resp.read().decode()
            except urllib.error.HTTPError as e:
                return e.code,''
        ui.get = get
        ui.SITE.write_text(f'''worker_processes 1;
user www-data;
pid {root}/nginx.pid;
error_log {root}/nginx.log;
events {{ worker_connections 64; }}
http {{
 access_log off;
 include /etc/nginx/mime.types;
 server {{
 listen 127.0.0.1:{port};
 server_name {ui.HOST};
 include {ui.CONF};
 location / {{
 proxy_pass http://127.0.0.1:8443;
 proxy_set_header Host $host;
 proxy_set_header X-Forwarded-Proto https;
 }}
 }}
}}
''')
        orig_render = ui.render
        ui.render = lambda meta: orig_render(meta).replace(b'/var/www/youzi-web',str(root/'www').encode())
        body = ui.render(None)
        ui.CONF.write_bytes(body)
        ui.write(ui.STATE,dict(active=ui.STOCK,config_sha256=ui.digest(body)))
        args=['nginx','-p',str(root)+'/', '-c',str(ui.SITE)]

        def reload():
            subprocess.run(args+['-t'],check=True)
            subprocess.run(args+['-s','reload'],check=True)
            time.sleep(0.7)
        ui.reload_nginx = reload
        proc = subprocess.Popen(args+['-g','daemon off;'])
        try:
            time.sleep(0.7)
            ui.need(proc.poll() is None, 'Temporary Nginx did not start')
            ui.control('check')
            ui.stage(meta,assets)
            ui.control('sync')
            ui.control('check')
            for name in [meta['entry'], *meta['styles'], *meta['preload']]:
                code, data = get(ui.PREFIX+name)
                ui.need(code == 200 and ui.digest(data.encode())==meta['files'][name], 'Wrong asset '+name)
            ui.control('rollback')
            ui.control('check')
            ui.control('resume')
            ui.control('prepare')
            ui.control('check')
            ui.need(get(ui.PREFIX+meta['entry'])[0]==200, 'Previous assets not retained')
            print("PASS: stock -> custom -> rollback -> resume -> prepare, original API and admin checks passed")
        finally:
            proc.terminate()
            proc.wait(timeout=12)


if __name__=='__main__':
    smoke(Path(sys.argv[1]))
