import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import controller as ui
import autodeploy_bridge as bridge
from bundle import digest

R = 'a' * 40
S = 'b' * 40


def sample():
    data = {f'x{i}.js':b'console.log(1)' for i in range(50)}
    data['style.css'] = b'body{margin:0}'
    return data


def fake(data):
    sink = io.BytesIO()
    with tarfile.open(fileobj=sink, mode='w:gz') as tf:
        for name, buf in data.items():
            info = tarfile.TarInfo(name)
            info.size = len(buf)
            tf.addfile(info, io.BytesIO(buf))
    blob = sink.getvalue()
    return dict(schema=1, repository=ui.REPO, revision=R, files={n:digest(b) for n,b in data.items()},
                entry='x0.js', styles=['style.css'], preload=['x1.js'], size=len(blob), sha256=digest(blob)), blob


class Controller(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in ('DATA','PUBLIC','CONF','SITE','STATE','ORIGINAL','PENDING','BACKEND','MAINTENANCE'):
            self.mock(ui, name, self.root/name)
        for folder in (ui.DATA,ui.PUBLIC,ui.BACKEND):
            folder.mkdir(mode=0o755)
        self.mock(ui,'backend',lambda:R)
        self.check = self.mock(ui,'check')
        self.reload = self.mock(ui,'reload_nginx')
        self.mock(ui,'baseline',lambda:b'location static {}\nlocation ~ / {\n    sub_filter \'<script x\' \'y\';\n# sub2api-maintenance\n}\n')
        ui.CONF.write_bytes(ui.render(None))
        ui.SITE.write_text('include '+str(ui.CONF)+';')
        ui.write(ui.STATE,dict(active='stock',config_sha256=digest(ui.CONF.read_bytes())))
        self.m,self.blob = fake(sample())
        self.f = sample()

    def mock(self, parent, name, *args):
        p = patch.object(parent,name,*args)
        self.addCleanup(p.stop)
        return p.start()

    def test_round_trip_and_routing(self):
        self.assertEqual(ui.archive_files(self.blob,self.m,R), self.f)
        ui.stage(self.m,self.f)
        ui.control('sync')
        self.assertIn('/youzi-ui/v1/x0.js', ui.CONF.read_text())
        self.assertIn('sub2api-maintenance',ui.CONF.read_text())
        self.assertEqual(ui.read(ui.STATE)['active'],R)
        ui.control('sync')
        self.assertEqual(self.reload.call_count,1)
        ui.control('stock')
        ui.control('sync')
        self.assertEqual(ui.read(ui.STATE)['active'],'stock')
        ui.control('resume')
        self.assertEqual(ui.read(ui.STATE)['active'],R)
        ui.control('rollback')
        self.assertEqual(ui.read(ui.STATE)['active'],'stock')
        self.assertTrue((ui.PUBLIC/'x0.js').exists())

    def test_same_backend_layout_rollback_and_restore(self):
        self.mock(ui,'backend',lambda:ui.BASE)
        bootstrap = ui.baseline().replace(b"'<script x'", b"""'<script type="module" crossorigin src="/youzi-ui/v1/old.js"'""")
        self.mock(ui,'baseline',lambda:bootstrap)
        ui.CONF.write_bytes(bootstrap)
        ui.write(ui.STATE,dict(active=ui.BASE,config_sha256=digest(bootstrap)))
        self.assertEqual(ui.desired(ui.BASE),ui.BASE)
        ui.stage(dict(self.m, revision=ui.BASE),self.f)
        ui.control('sync')
        self.assertEqual(ui.read(ui.STATE)['active'],ui.LAYOUT)
        self.assertIn('x0.js',ui.CONF.read_text())
        ui.control('check')
        ui.control('rollback')
        self.assertEqual(ui.CONF.read_bytes(),bootstrap)
        ui.control('sync')
        self.assertEqual(ui.read(ui.STATE)['active'],ui.BASE)
        ui.control('resume')
        self.assertEqual(ui.read(ui.STATE)['active'],ui.LAYOUT)
        self.assertFalse(ui.compatible(ui.LAYOUT,S))
        ui.control('prepare')
        self.assertEqual(ui.read(ui.STATE)['active'],ui.STOCK)

    def test_console_release_is_version_scoped_and_rolls_back(self):
        ui.stage(self.m,self.f)
        ui.control('sync')
        old = ui.CONF.read_bytes()
        real = ui.baseline()
        self.mock(ui,'baseline',lambda:real.replace(b'location ~ / {',b'location ~ ^/(?:keys)/?$ {'))
        ui.stage(dict(self.m,scope='console-v1'),self.f)
        self.assertFalse(ui.compatible('console-'+R,S))
        ui.control('sync')
        self.assertEqual(ui.read(ui.STATE)['active'],'console-'+R)
        self.assertTrue(ui.CONF.read_text().startswith(ui.ADMIN_MARK))
        self.assertIn('admin/users',ui.CONF.read_text())
        self.assertNotIn('api/v1/',ui.CONF.read_text())
        self.assertNotIn('admin/.*',ui.CONF.read_text())
        ui.control('rollback')
        self.assertEqual(ui.read(ui.STATE)['active'],R)
        self.assertIn('x0.js',ui.CONF.read_text())
        self.assertNotIn('admin/users',ui.CONF.read_text())
        ui.control('resume')
        self.assertIn('admin/users',ui.CONF.read_text())
        ui.control('prepare')
        self.assertNotIn('admin/users',ui.CONF.read_text())

    def test_console_download_selects_correct_candidate(self):
        old = ui.baseline()
        self.mock(ui,'baseline',lambda:old.replace(b'location ~ / {',b'location ~ ^/(?:keys)/?$ {'))
        self.mock(ui,'download',lambda rev:(dict(self.m,scope='console-v1'),self.f))
        ui.control('sync')
        self.assertEqual(ui.read(ui.STATE)['active'],'console-'+R)
        self.assertIn('admin/dashboard',ui.CONF.read_text())

    def test_bad_release_and_traversal(self):
        for blob,sha in [(self.blob+b'x',R),(self.blob,S)]:
            with self.assertRaises(ValueError): ui.archive_files(blob,self.m,sha)
        d = sample()
        d['../foreign.js'] = b'x'
        m,b = fake(d)
        with self.assertRaises(ValueError): ui.archive_files(b,m,R)
        self.m['files']['x3.js']='0'*64
        with self.assertRaises(ValueError): ui.archive_files(self.blob,self.m,R)

    def test_frontend_only_release_keeps_previous_console_and_backend_binding(self):
        original = ui.baseline()
        self.mock(ui,'baseline',lambda:original.replace(b'location ~ / {',b'location ~ ^/(?:keys)/?$ {'))
        ui.stage(dict(self.m,scope='console-v1'),self.f)
        ui.control('sync')
        before = ui.CONF.read_bytes()
        ui.stage(dict(self.m,scope='console-v1',entry='x2.js'),self.f,side_by_side=True)
        target = ui.desired(R)
        self.assertNotEqual(target,'console-'+R)
        self.assertFalse(ui.compatible(target,S))
        self.assertEqual(ui.desired(S),S)
        ui.control('sync')
        self.assertIn('x2.js',ui.CONF.read_text())
        ui.control('rollback')
        self.assertEqual(ui.CONF.read_bytes(),before)
        ui.control('resume')
        self.assertEqual(ui.read(ui.STATE)['active'],target)

    def test_download_and_revision(self):
        tag = 'youzi-web-'+R
        manifest = json.dumps(self.m).encode()
        assets = [{'name':n,'browser_download_url':'https://github.com/'+ui.REPO+'/releases/download/'+tag+'/'+n,
                   'size':len(v),'digest':'sha256:'+digest(v)}
                  for n,v in [('web.json',manifest),('assets.tar.gz',self.blob)]]
        release = dict(tag_name=tag,draft=False,target_commitish=R,assets=assets)
        fetch = self.mock(ui,'fetch')
        fetch.side_effect = [json.dumps(release).encode(),manifest,self.blob]
        self.assertEqual(ui.download(R),(self.m,self.f))
        release['target_commitish'] = S
        fetch.side_effect = [json.dumps(release).encode()]
        with self.assertRaises(ValueError): ui.download(R)

    def test_prevents_collision(self):
        (ui.PUBLIC/'x0.js').write_bytes(b'prior')
        with self.assertRaises(ValueError): ui.stage(self.m,self.f)
        self.assertEqual((ui.PUBLIC/'x0.js').read_bytes(),b'prior')

    def test_failed_check_quarantines_and_recovers(self):
        ui.stage(self.m,self.f)
        self.check.side_effect = [RuntimeError('candidate not healthy'),None]
        with self.assertRaises(RuntimeError): ui.control('sync')
        self.assertEqual(ui.read(ui.STATE)['active'],'stock')
        self.assertEqual(ui.read(ui.STATE)['failed'],R)
        self.assertFalse(ui.PENDING.exists())
        ui.control('sync')
        self.assertEqual(self.reload.call_count,2)

    def test_recover_interrupted_switch(self):
        ui.stage(self.m,self.f)
        target = ui.render(self.m)
        ui.write(ui.PENDING,dict(target=R,planned=digest(target),before=ui.read(ui.STATE)))
        ui.CONF.write_bytes(target)
        ui.control('sync')
        self.assertEqual(ui.CONF.read_bytes(),ui.render(None))
        self.assertFalse(ui.PENDING.exists())

    def test_prepare_and_delayed_ui(self):
        ui.stage(self.m,self.f)
        ui.control('sync')
        ui.control('prepare')
        self.assertEqual(ui.read(ui.STATE)['active'],'stock')
        self.mock(ui,'backend',lambda:S)
        self.mock(ui,'download',lambda sha:None)
        ui.control('sync')
        self.assertEqual(ui.read(ui.STATE)['active'],'stock')
        with self.assertRaises(ValueError):ui.switch(S,R,ui.read(ui.STATE))

    def test_bad_nginx_config_rolls_back(self):
        ui.stage(self.m,self.f)
        self.reload.side_effect=[RuntimeError('nginx validation failed'), None]
        with self.assertRaises(RuntimeError):ui.control('sync')
        self.assertEqual(ui.CONF.read_bytes(),ui.render(None))

    def test_no_change_during_maintenance_or_drift(self):
        ui.MAINTENANCE.touch()
        ui.control('sync')
        ui.MAINTENANCE.unlink()
        ui.CONF.write_text('# deliberate operator edit')
        with self.assertRaises(ValueError):ui.control('sync')
        self.reload.assert_not_called()

    def test_health_threshold_and_hold(self):
        ui.stage(self.m,self.f)
        ui.control('sync')
        self.check.side_effect = [RuntimeError('bad'),RuntimeError('bad'),None]
        self.mock(ui,'get',lambda u:(200,''))
        for _ in range(2):
            with self.assertRaises(RuntimeError):ui.control('sync')
        self.assertTrue(ui.read(ui.STATE)['hold'])
        self.assertEqual(ui.read(ui.STATE)['active'],'stock')

    def test_bridge_order_and_separation(self):
        events = []
        app = types.SimpleNamespace(activate=lambda *a:events.append('database'))
        bridge.wrap(app)
        def hook(cmd):
            events.append(cmd)
            if cmd=='sync': raise RuntimeError('release unavailable')
        self.mock(ui,'control',hook)
        app.activate(None,None)
        self.assertEqual(events,['prepare','database','sync'])

    def test_bridge_stops_before_application_writes(self):
        app = types.SimpleNamespace(activate=lambda *a:self.fail('backend must remain unchanged'))
        bridge.wrap(app)
        self.mock(ui,'control').side_effect=RuntimeError('precheck failed')
        with self.assertRaises(RuntimeError):app.activate(None,None)
