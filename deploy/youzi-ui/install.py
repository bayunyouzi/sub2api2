#!/usr/bin/env python3
"""One-time enrollment on the verified installation. Does not restart the app."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys

import autodeploy_bridge as bridge
import controller as ui

HERE = Path(__file__).resolve().parent
UNIT = Path('/etc/systemd/system')
ADAPTER = UNIT/'sub2api-autodeploy.service.d/youzi-ui.conf'
PROGRAMS = ('bundle.py','controller.py','autodeploy_bridge.py')
UNITS = {'youzi-ui.service':UNIT/'youzi-ui.service', 'youzi-ui.timer':UNIT/'youzi-ui.timer',
         'youzi-ui.conf':ADAPTER}


def system(*params):
    subprocess.run(['systemctl',*params],check=True,timeout=40)


def install():
    ui.need(os.geteuid()==0,'Root installation required')
    ui.need(ui.run('systemctl','is-active','sub2api-autodeploy.timer')=='active','Check backend timer')
    ui.need(not any(path.exists() or path.is_symlink() for path in UNITS.values()),'Existing UI units need review')
    ui.need(not ADAPTER.parent.is_symlink() and not ui.HOME.is_symlink(), 'Unexpected install target')
    ui.need(not ui.MAINTENANCE.exists() and not (ui.BACKEND/'transaction.json').exists(),
            'Maintenance already in progress')
    app = bridge.load()
    ui.need(app.WORK==ui.BACKEND and app.MAINTENANCE==ui.MAINTENANCE, 'Unexpected deployment folder')
    with ui.LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ui.need(ui.run('systemctl','show','-p','ActiveState','--value','sub2api-autodeploy.service')=='inactive',
                'Backend check is running; retry later')
        ui.HOME.mkdir(mode=0o700,exist_ok=True)
        ui.need(ui.HOME.stat().st_uid==0 and not ui.HOME.stat().st_mode & 0o077,'Unsafe directory')
        ui.DATA.mkdir(mode=0o700,exist_ok=True)
        ui.need(not ui.DATA.is_symlink(),'Unexpected state directory')
        for f in PROGRAMS:
            ui.atomic(ui.HOME/f,(HERE/f).read_bytes())
        if not ui.STATE.exists():
            ui.control('enroll')
        ui.control('check')
        subprocess.run(['/usr/bin/python3','-B',str(ui.HOME/'autodeploy_bridge.py'),'--self-test'],check=True)
        ADAPTER.parent.mkdir(mode=0o755,exist_ok=True)
        try:
            for f,dst in UNITS.items():
                ui.atomic(dst,(HERE/f).read_bytes(),0o644)
            system('daemon-reload')
            subprocess.run(['systemd-analyze','verify',str(UNIT/'youzi-ui.service'),str(UNIT/'youzi-ui.timer'),
                            str(UNIT/'sub2api-autodeploy.service')],check=True,timeout=35)
            ui.need(str(ui.HOME/'autodeploy_bridge.py') in ui.run(
                'systemctl','show','-p','ExecStart','sub2api-autodeploy.service'),'Drop-in inactive')
            system('enable','--now','youzi-ui.timer')
            ui.need(ui.run('systemctl','is-active','youzi-ui.timer')=='active','UI timer inactive')
        except BaseException:
            subprocess.run(['systemctl','disable','--now','youzi-ui.timer'],check=False)
            for f,dst in UNITS.items():
                if dst.exists() and dst.read_bytes()==(HERE/f).read_bytes():
                    dst.unlink()
            system('daemon-reload')
            raise
    system('start','youzi-ui.service')
    ui.log('Enrollment complete. Application image and live Nginx configuration are unchanged.')


if __name__ == '__main__':
    os.umask(0o077)
    install()
