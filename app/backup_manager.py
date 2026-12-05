"""Backups PostgreSQL em volume dedicado; nunca restaura ou modifica dados de negócio."""
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, unquote, parse_qsl
from .config import DATABASE_URL, TZ

NAME = re.compile(r'horta-\d{8}T\d{12}Z\.dump')
DEFAULTS = {'enabled': True, 'hour': '00:00'}


def mounted(path):
    # Linux mountinfo also detects bind mounts. Never accept the root filesystem.
    if path == Path('/'):
        return False
    if path.is_mount():
        return True
    try:
        return str(path) in [line.split()[4].replace('\\040', ' ') for line in Path('/proc/self/mountinfo').read_text().splitlines()]
    except OSError:
        return False


def mount_path():
    custom = os.getenv('BACKUP_VOLUME_PATH', '').strip()
    native = os.getenv('RAILWAY_VOLUME_MOUNT_PATH', '').strip()
    raw = custom or native
    if not raw or not os.path.isabs(raw):
        raise RuntimeError('Configure BACKUP_VOLUME_PATH ou monte um volume Railway (RAILWAY_VOLUME_MOUNT_PATH).')
    mount = Path(raw).resolve()
    if native and (not os.path.isabs(native) or Path(native).resolve() != mount):
        raise RuntimeError('BACKUP_VOLUME_PATH diverge do volume montado pela Railway.')
    if not mounted(mount):
        raise RuntimeError('Volume de backup não montado. Nenhum arquivo será salvo no disco temporário.')
    return mount


def folder():
    mount = mount_path()
    root = mount / 'horta-backups'
    try:
        if root.is_symlink():
            raise RuntimeError('Diretório de backup não pode ser um link simbólico.')
        root.mkdir(mode=0o700, exist_ok=True)
        root.chmod(0o700)
        with tempfile.NamedTemporaryFile(dir=root):
            pass
    except OSError:
        raise RuntimeError('Volume montado, mas o aplicativo não consegue gravar no diretório de backup.') from None
    return root


def diagnostics():
    import shutil
    result = {'custom': bool(os.getenv('BACKUP_VOLUME_PATH', '').strip()),
              'native': bool(os.getenv('RAILWAY_VOLUME_MOUNT_PATH', '').strip()),
              'dump': bool(shutil.which('pg_dump')), 'restore': bool(shutil.which('pg_restore')),
              'path': '', 'mounted': False, 'writable': False, 'free': None}
    try:
        mount = mount_path()
        result.update(path=str(mount), mounted=True, free=shutil.disk_usage(mount).free)
        folder()
        result['writable'] = True
    except (OSError, RuntimeError):
        pass
    return result


def read_json(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text())


def write_json(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=False)
            f.flush(); os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def settings(root):
    return read_json(root / 'settings.json', DEFAULTS.copy())


@contextmanager
def lock(root):
    with (root / '.backup.lock').open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def history(root):
    rows = []
    for path in root.glob('horta-*.dump.json'):
        name = path.name[:-5]
        if NAME.fullmatch(name) and (root / name).is_file():
            item = read_json(path, {})
            if item.get('name') == name:
                rows.append(item)
    return sorted(rows, key=lambda item: item['completed'], reverse=True)


def pg_env(database_url=None):
    url = urlsplit((database_url or DATABASE_URL).replace('postgresql+psycopg2://', 'postgresql://', 1))
    if url.scheme not in ('postgresql', 'postgres') or not url.hostname or not url.path.lstrip('/'):
        raise RuntimeError('Backup exige um banco PostgreSQL configurado.')
    env = {k:v for k,v in os.environ.items() if not k.startswith('PG')}
    env.update(PGHOST=url.hostname, PGPORT=str(url.port or 5432), PGUSER=unquote(url.username or ''),
               PGPASSWORD=unquote(url.password or ''), PGDATABASE=unquote(url.path.lstrip('/')), PGCONNECT_TIMEOUT='20')
    for k,v in parse_qsl(url.query):
        if k in ('sslmode', 'sslrootcert', 'sslcert', 'sslkey'):
            env['PG'+k.upper()] = v
    return env


def checksum(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def command(args, env):
    try:
        subprocess.run(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=1800)
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError('Falha em '+args[0]+'. Confira conexão, versão PostgreSQL e espaço disponível.') from None


def record_success(name, sha, size, completed):
    from .db import SessionLocal
    from .models import BackupRun
    with SessionLocal() as db:
        db.add(BackupRun(completed_at=completed.replace(tzinfo=None), object_key='volume/'+name, sha256=sha, size_bytes=size))
        db.commit()


def due(root, now):
    config = settings(root)
    if not config['enabled'] or now.strftime('%H:%M') < config['hour']:
        return False
    last = read_json(root / 'status.json', {})
    if last.get('automatic_day') == now.date().isoformat():
        # Retry failures after an hour, including a crash during a job.
        if last.get('automatic_success'):
            return False
        if last.get('automatic_attempt') and now.timestamp() - last['automatic_attempt'] < 3600:
            return False
    return True


def run(actor=None):
    root = folder()
    with lock(root) as acquired:
        if not acquired:
            return False
        now = datetime.now(TZ)
        automatic = actor is None
        if automatic and not due(root, now):
            return False
        status = read_json(root / 'status.json', {})
        if automatic:
            status.update(automatic_day=now.date().isoformat(), automatic_attempt=now.timestamp(), automatic_success=False)
        status.update(state='running', actor=actor or 'Automático', started=now.isoformat(), message='Backup em execução.')
        write_json(root / 'status.json', status)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        name = 'horta-'+stamp+'.dump'
        path = root / name
        tmp = root / (name+'.partial')
        try:
            # Clean only abandoned temporary files from this routine, under lock.
            for stale in root.glob('horta-*.dump.partial'):
                if NAME.fullmatch(stale.name[:-8]):
                    stale.unlink()
            env = pg_env()
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600); os.close(fd)
            command(['pg_dump','--no-password','--format=custom','--file',str(tmp)], env)
            if not tmp.stat().st_size:
                raise RuntimeError('Arquivo de backup vazio.')
            command(['pg_restore','--list',str(tmp)], env)
            command(['pg_restore','--file','/dev/null',str(tmp)], env)
            sha, size = checksum(tmp), tmp.stat().st_size
            with tmp.open('rb') as f: os.fsync(f.fileno())
            os.replace(tmp,path)
            completed = datetime.now(timezone.utc)
            write_json(root / (name+'.json'), dict(name=name, sha256=sha, size=size, completed=completed.isoformat(), local=completed.astimezone(TZ).strftime('%d/%m/%Y %H:%M'), actor=actor or 'Automático'))
            record_success(name,sha,size,completed)
            if automatic:
                status['automatic_success'] = True
            status.update(state='ok', message='Backup criado e arquivo verificado.')
            # Retention only after successful backup; never delete the latest copy.
            for row in history(root):
                if row['name'] != name and datetime.fromisoformat(row['completed']) < completed - timedelta(days=30):
                    (root / row['name']).unlink(missing_ok=True)
                    (root / (row['name']+'.json')).unlink(missing_ok=True)
            return True
        except Exception as exc:
            status.update(state='error', message=str(exc) if type(exc) is RuntimeError else 'Falha no backup ou no registro. Consulte a configuração e o espaço do volume.')
            return False
        finally:
            tmp.unlink(missing_ok=True)
            status['finished'] = datetime.now(TZ).isoformat()
            write_json(root / 'status.json', status)
