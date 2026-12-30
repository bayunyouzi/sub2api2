#!/usr/bin/env python3
"""Use the original backend updater and its lock. Add one pre-switch check."""
import importlib.util
import os
import sys
import controller as web

PIN = "4dfb5b742a7266b3e6d5b0073d90589e583d23422fa6195cde9350947760f460"


def wrap(app):
    activate = app.activate

    def guarded(metadata, configuration):
        # Under the original lock after image, preflight and head verification.
        # Do not let a stale custom UI serve against a different backend.
        web.control('prepare')
        try:
            return activate(metadata, configuration)
        finally:
            # An independent timer retries after release publication. No UI error
            # may call database recovery, or undo committed customer writes.
            try:
                if not web.MAINTENANCE.exists() and not (web.BACKEND / 'transaction.json').exists():
                    web.control('sync')
            except Exception as exc:
                web.log('UI sync deferred:', type(exc).__name__)
    app.activate = guarded


def load():
    original = web.BACKEND / 'autodeploy.py'
    web.need(web.digest(original.read_bytes()) == PIN, 'Validate changed backend controller before upgrading the bridge')
    spec = importlib.util.spec_from_file_location('stock_deploy', original)
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    return app


if __name__ == '__main__':
    os.umask(0o077)
    try:
        app = load()
        wrap(app)
        if sys.argv[1:] == ['--self-test']:
            web.need(app.WORK == web.BACKEND and app.MAINTENANCE == web.MAINTENANCE, 'Controller layout changed')
            web.log("Backend updater integration OK")
        else:
            app.main()
    except Exception as exc:
        web.log(type(exc).__name__, str(exc)[:280])
        raise SystemExit(1)
