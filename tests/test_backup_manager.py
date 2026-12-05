"""Local, sem acesso ao banco real ou ao armazenamento Railway."""
import os, sys, tempfile, unittest, re
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from fastapi.testclient import TestClient
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
workspace=tempfile.TemporaryDirectory()
os.environ['DATABASE_URL']='sqlite:///'+str(Path(workspace.name)/'test.db')
os.environ['ADMIN_EMAIL']='backup-test@example.invalid'
os.environ['ADMIN_PASSWORD']='test-password-123'
os.environ['COOKIE_SECURE']='0'
from app import backup_manager as m
from app.main import app
from app.db import SessionLocal
from app.models import User, BackupRun
from app.security import hash_password
from sqlalchemy import select

class BackupManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
    def fake_command(self,args,env):
        if args[0]=='pg_dump': Path(args[-1]).write_bytes(b'PGDMP-test')
    def test_success_and_retention(self):
        old='horta-20200101T000000000000Z.dump';(self.root/old).write_bytes(b'old')
        m.write_json(self.root/(old+'.json'),dict(name=old,completed='2020-01-01T00:00:00+00:00'))
        with patch.object(m,'folder',return_value=self.root),patch.object(m,'pg_env',return_value={}),patch.object(m,'command',side_effect=self.fake_command),patch.object(m,'record_success') as recorded:
            self.assertTrue(m.run('Admin #1'));recorded.assert_called_once()
        self.assertFalse((self.root/old).exists());rows=m.history(self.root);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['actor'],'Admin #1');self.assertEqual(rows[0]['sha256'],m.checksum(self.root/rows[0]['name']))
    def test_failure_does_not_remove_old_backup(self):
        old='horta-20200101T000000000000Z.dump';(self.root/old).write_bytes(b'old')
        with patch.object(m,'folder',return_value=self.root),patch.object(m,'pg_env',return_value={}),patch.object(m,'command',side_effect=RuntimeError('Falha em pg_dump')),patch.object(m,'record_success') as recorded:
            self.assertFalse(m.run('Admin'));recorded.assert_not_called()
        self.assertTrue((self.root/old).exists());self.assertEqual(m.read_json(self.root/'status.json',{})['state'],'error');self.assertFalse(list(self.root.glob('*.partial')))
    def test_schedule_and_lock(self):
        now=datetime(2026,12,5,0,1,tzinfo=m.TZ)
        self.assertTrue(m.due(self.root,now));m.write_json(self.root/'status.json',dict(automatic_day='2026-12-05',automatic_success=True));self.assertFalse(m.due(self.root,now))
        self.assertTrue(m.due(self.root,now+timedelta(days=1)))
        with m.lock(self.root) as first:
            self.assertTrue(first)
            with m.lock(self.root) as second:self.assertFalse(second)
    def test_volume_required(self):
        with patch.dict(os.environ,{'BACKUP_VOLUME_PATH':str(self.root),'RAILWAY_VOLUME_MOUNT_PATH':''}):
            with self.assertRaises(RuntimeError):m.folder()
    def test_admin_routes(self):
        with patch.object(m,'folder',return_value=self.root),patch.object(m,'pg_env',return_value={}),patch.object(m,'command',side_effect=self.fake_command):
            m.write_json(self.root/'settings.json',{'enabled':False,'hour':'00:00'})
            with TestClient(app) as client:
                self.assertEqual(client.get('/admin/backups').status_code,403)
                client.post('/login',data={'email':os.environ['ADMIN_EMAIL'],'password':os.environ['ADMIN_PASSWORD']})
                r=client.get('/admin/backups');self.assertEqual(r.status_code,200)
                token=re.search(r'name="token" value="([^"]+)"',r.text).group(1)
                self.assertEqual(client.post('/admin/backups/executar',data={'token':'bad'}).status_code,403)
                self.assertEqual(client.post('/admin/backups/restaurar',data={'token':'bad','name':'bad','confirmation':'RESTAURAR EM BANCO SEPARADO'}).status_code,403)
                self.assertEqual(client.post('/admin/backups/restaurar',data={'token':token,'name':'bad','confirmation':'errada'}).status_code,400)
                self.assertEqual(client.post('/admin/backups/executar',data={'token':token},follow_redirects=False).status_code,303)
                row=m.history(self.root)[0];self.assertEqual(client.get('/admin/backups/baixar/'+row['name']).content,b'PGDMP-test')
                with SessionLocal() as db:
                    self.assertIsNotNone(db.scalar(select(BackupRun)))
                    db.add(User(company_id=1,name='Outro administrador',email='other@example.invalid',password_hash=hash_password('other-password'),role='ADMIN'));db.commit()
                client.get('/logout');client.post('/login',data={'email':'other@example.invalid','password':'other-password'})
                self.assertEqual(client.get('/admin/backups/baixar/'+row['name']).status_code,403)
                self.assertEqual(client.get('/admin/backups').status_code,403)

if __name__=='__main__':unittest.main(verbosity=2)
