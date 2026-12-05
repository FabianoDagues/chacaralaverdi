import importlib.util
import io
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

# Testa o fluxo sem credenciais, rede, pg_dump instalado ou banco real.
fake_boto=types.ModuleType('boto3');fake_boto.client=lambda *a,**kw:None
sys.modules['boto3']=fake_boto
spec=importlib.util.spec_from_file_location('backup_job',Path(__file__).resolve().parents[1]/'backup/run_backup.py')
job=importlib.util.module_from_spec(spec);spec.loader.exec_module(job)


class S3:
    def __init__(self,corrupt=False):self.data=None;self.corrupt=corrupt
    def upload_file(self,path,bucket,key,ExtraArgs):self.data=Path(path).read_bytes()
    def get_object(self,**kw):
        data=b'broken' if self.corrupt else self.data
        return {'ContentLength':len(data),'Body':io.BytesIO(data)}


class BackupTests(unittest.TestCase):
    def run_job(self,s3,fail=False):
        def command(args,env,**kwargs):
            assert all('password123' not in a for a in args)
            assert env['PGPASSWORD']=='password123'
            if args[0]=='pg_dump' and not fail:Path(args[-1]).write_bytes(b'PGDMP-test-data')
            return types.SimpleNamespace(returncode=1 if fail else 0)
        with patch.dict(os.environ,{'DATABASE_URL':'postgresql://tester:password123@db/test','BACKUP_BUCKET':'test'},clear=True),patch.object(job.boto3,'client',return_value=s3),patch.object(job.subprocess,'run',side_effect=command),patch.object(job,'record_success') as recorded:
            try:
                job.run()
            except Exception:
                recorded.assert_not_called()
                raise
            recorded.assert_called_once()
            self.assertEqual(recorded.call_args.args[3],len(s3.data))
    def test_verified_upload(self):
        self.run_job(S3())
    def test_corrupt_remote_copy_fails(self):
        with self.assertRaises(RuntimeError):self.run_job(S3(True))
    def test_dump_failure_never_uploads(self):
        s=S3()
        with self.assertRaises(RuntimeError):self.run_job(s,True)
        self.assertIsNone(s.data)
if __name__=='__main__':unittest.main(verbosity=2)
