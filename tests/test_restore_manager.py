import os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import backup_manager as m, restore_manager as r

class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.name='horta-20261205T010203123456Z.dump'
        self.file=self.root/self.name; self.file.write_bytes(b'PGDMP-example')
        m.write_json(self.root/(self.name+'.json'),dict(name=self.name,size=self.file.stat().st_size,sha256=m.checksum(self.file)))
        self.source={'PGHOST':'production','PGPORT':'5432','PGDATABASE':'railway'}
        self.target={'PGHOST':'recovery','PGPORT':'5432','PGDATABASE':'railway'}
    def test_native_mount(self):
        with patch.dict(os.environ,{'BACKUP_VOLUME_PATH':'','RAILWAY_VOLUME_MOUNT_PATH':str(self.root)}),patch.object(m,'mounted',return_value=True):
            self.assertEqual(m.folder(),self.root/'horta-backups')
            self.assertTrue(m.diagnostics()['writable'])
    def test_wrong_mount(self):
        with patch.dict(os.environ,{'BACKUP_VOLUME_PATH':'/other','RAILWAY_VOLUME_MOUNT_PATH':str(self.root)}):
            with self.assertRaises(RuntimeError): m.folder()
    def test_not_mounted(self):
        with patch.dict(os.environ,{'BACKUP_VOLUME_PATH':'','RAILWAY_VOLUME_MOUNT_PATH':str(self.root)}),patch.object(m,'mounted',return_value=False):
            with self.assertRaises(RuntimeError): m.folder()
    def test_corrupt_file(self):
        self.file.write_bytes(b'bad')
        with self.assertRaises(RuntimeError): r.verified_file(self.root,self.name)
        with self.assertRaises(RuntimeError): r.verified_file(self.root,'../other.dump')
    def test_same_target_rejected(self):
        with patch.dict(os.environ,{'RESTORE_TARGET_DATABASE_URL':'postgresql://u:p@production/railway'}),patch.object(m,'pg_env',return_value=self.source):
            with self.assertRaises(RuntimeError): r.target_env()
    def exercise(self, identities, expected):
        with patch.object(m,'folder',return_value=self.root),patch.object(r,'target_env',return_value=(self.source,self.target)),patch.object(r,'inspect_database',side_effect=identities),patch.object(m,'command') as command:
            self.assertEqual(r.restore(self.name,'Admin #1'),expected)
            if expected:
                self.assertEqual(command.call_count,2)
                args,env=command.call_args.args
                self.assertIn('--single-transaction',args); self.assertNotIn('--clean',args); self.assertEqual(env,self.target)
            else: command.assert_not_called()
        self.assertEqual(m.read_json(self.root/'restore-status.json',{})['state'],'ok' if expected else 'error')
        self.assertEqual(len(list(self.root.glob('restore-20*.json'))),1)
    def test_empty_target(self): self.exercise([(('railway','10.0.0.1',5432),True),(('railway','10.0.0.2',5432),False)],True)
    def test_occupied_target(self): self.exercise([(('railway','10.0.0.1',5432),True),(('railway','10.0.0.2',5432),True)],False)
    def test_alias_same_target(self): self.exercise([(('railway','10.0.0.1',5432),True),(('railway','10.0.0.1',5432),False)],False)

if __name__=='__main__': unittest.main(verbosity=2)
