"""Recovery into an explicitly configured, empty, isolated PostgreSQL database.
Never cleans or overwrites the production database; activation is manual.
"""
import os
from datetime import datetime, timezone
from . import backup_manager as m


def target_configured():
    return bool(os.getenv('RESTORE_TARGET_DATABASE_URL', '').strip())


def target_env():
    url = os.getenv('RESTORE_TARGET_DATABASE_URL', '').strip()
    if not url:
        raise RuntimeError('Configure RESTORE_TARGET_DATABASE_URL com um PostgreSQL separado e vazio.')
    source = m.pg_env()
    target = m.pg_env(url)
    keys = ('PGHOST', 'PGPORT', 'PGDATABASE')
    if all(source[k] == target[k] for k in keys):
        raise RuntimeError('O destino não pode ser o banco de produção.')
    return source, target


def inspect_database(env):
    import psycopg2
    # No secrets in process arguments, output or audit metadata.
    keys = {'PGHOST':'host','PGPORT':'port','PGUSER':'user','PGPASSWORD':'password',
            'PGDATABASE':'dbname','PGCONNECT_TIMEOUT':'connect_timeout','PGSSLMODE':'sslmode',
            'PGSSLROOTCERT':'sslrootcert','PGSSLCERT':'sslcert','PGSSLKEY':'sslkey'}
    conn = psycopg2.connect(**{v:env[k] for k,v in keys.items() if k in env})
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT current_database(), inet_server_addr()::text, inet_server_port()')
            identity = cur.fetchone()
            cur.execute("""SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname NOT IN ('public','information_schema','pg_catalog') AND nspname NOT LIKE 'pg_%')
              OR EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public')
              OR EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public')
              OR EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname='public')
              OR EXISTS (SELECT 1 FROM pg_extension WHERE extname <> 'plpgsql')""")
            occupied = cur.fetchone()[0]
        return identity, occupied
    finally:
        conn.close()


def verified_file(root, name):
    if not m.NAME.fullmatch(name):
        raise RuntimeError('Nome de arquivo inválido.')
    path = root / name
    meta = root / (name+'.json')
    if not path.is_file() or path.is_symlink() or not meta.is_file() or meta.is_symlink():
        raise RuntimeError('Backup não encontrado no histórico.')
    row = m.read_json(meta, {})
    if row.get('name') != name or row.get('size') != path.stat().st_size or row.get('sha256') != m.checksum(path):
        raise RuntimeError('Backup não passou na verificação de integridade.')
    return path


def restore(name, actor):
    root = m.folder()
    with m.lock(root) as acquired:
        if not acquired:
            return False
        status = dict(state='running', actor=actor, name=name, started=datetime.now(timezone.utc).isoformat(), message='Restauração isolada em execução.')
        m.write_json(root/'restore-status.json', status)
        try:
            path = verified_file(root, name)
            source, target = target_env()
            source_id, _ = inspect_database(source)
            target_id, occupied = inspect_database(target)
            if source_id == target_id or occupied:
                raise RuntimeError('Destino igual à produção ou não vazio. Nenhum dado foi substituído.')
            m.command(['pg_restore','--list',str(path)], target)
            m.command(['pg_restore','--single-transaction','--exit-on-error','--no-owner','--no-privileges','--no-password','--dbname',target['PGDATABASE'],str(path)], target)
            status.update(state='ok', message='Restauração concluída no banco separado. Valide os dados antes de qualquer troca de conexão. Produção não alterada.')
            return True
        except Exception as exc:
            status.update(state='error', message=str(exc) if type(exc) is RuntimeError else 'Falha ao conectar ou restaurar no destino isolado. Confira configuração e permissões.')
            return False
        finally:
            status['finished'] = datetime.now(timezone.utc).isoformat()
            m.write_json(root/'restore-status.json',status)
            # Keep a separate audit file for every attempt, outside the database.
            stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            m.write_json(root/('restore-'+stamp+'.json'),status)
