"""Serviço separado: exporta o banco e verifica a cópia externa. Nunca restaura nem apaga dados."""
import os
import sys
import hashlib
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, unquote
import boto3


def required(name):
    value=os.environ.get(name)
    if not value:raise RuntimeError('Variável obrigatória ausente: '+name)
    return value


def record_success(pg, key, sha, size):
    # Executado somente depois de verificar integralmente a cópia externa.
    import psycopg2
    conn = psycopg2.connect(host=pg['PGHOST'], port=pg['PGPORT'], user=pg['PGUSER'],
        password=pg['PGPASSWORD'], dbname=pg['PGDATABASE'], connect_timeout=20,
        **({'sslmode': pg['PGSSLMODE']} if 'PGSSLMODE' in pg else {}),
        **({'sslrootcert': pg['PGSSLROOTCERT']} if 'PGSSLROOTCERT' in pg else {}))
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO backup_runs (completed_at, object_key, sha256, size_bytes) VALUES (%s,%s,%s,%s)',
                    (datetime.now(timezone.utc).replace(tzinfo=None), key, sha, size))
    finally:
        conn.close()


def run():
    url=urlsplit(required('DATABASE_URL').replace('postgresql+psycopg2://','postgresql://',1))
    if url.scheme not in ('postgres','postgresql'):raise RuntimeError('Use PostgreSQL.')
    pg=os.environ.copy()
    pg.update(PGHOST=url.hostname or '',PGPORT=str(url.port or 5432),PGUSER=unquote(url.username or ''),PGPASSWORD=unquote(url.password or ''),PGDATABASE=unquote(url.path.lstrip('/')),PGCONNECT_TIMEOUT='20')
    for key,value in parse_qsl(url.query):
        if key in ('sslmode','sslrootcert'):pg['PG'+key.upper()]=value
    bucket=required('BACKUP_BUCKET')
    endpoint=os.getenv('BACKUP_ENDPOINT_URL')
    if endpoint and not endpoint.startswith('https://'):raise RuntimeError('O destino do backup deve usar HTTPS.')
    s3=boto3.client('s3',endpoint_url=os.getenv('BACKUP_ENDPOINT_URL') or None,region_name=os.getenv('AWS_DEFAULT_REGION','us-east-1'))
    stamp=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H-%M-%S-%fZ')
    prefix=os.getenv('BACKUP_PREFIX','horta').strip('/')
    key=f'{prefix}/{stamp}.dump'
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'database.dump'
        # Credentials stay in the child environment, not command arguments or logs.
        for command in [['pg_dump','--format=custom','--file',str(path)],['pg_restore','--list',str(path)]]:
            r=subprocess.run(command,env=pg,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            if r.returncode:raise RuntimeError('Falha em '+command[0]+'. Confira conexão, permissões e compatibilidade da versão PostgreSQL.')
        if path.stat().st_size==0:raise RuntimeError('Arquivo vazio.')
        def digest(stream):
            h=hashlib.sha256()
            for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
            return h.hexdigest()
        with path.open('rb') as f:sha=digest(f)
        args={'Metadata':{'sha256':sha},'ContentType':'application/octet-stream'}
        if os.getenv('BACKUP_SSE'):args['ServerSideEncryption']=os.environ['BACKUP_SSE']
        s3.upload_file(str(path),bucket,key,ExtraArgs=args)
        obj=s3.get_object(Bucket=bucket,Key=key)
        try:
            if obj['ContentLength']!=path.stat().st_size or digest(obj['Body'])!=sha:raise RuntimeError('Verificação da cópia remota falhou.')
        finally:obj['Body'].close()
        record_success(pg, key, sha, path.stat().st_size)
        print('BACKUP_OK',stamp,'bytes='+str(path.stat().st_size),'sha256='+sha,flush=True)
    # Retenção deve ser configurada no bucket; este programa não remove backups.


if __name__=='__main__':
    try:run()
    except Exception as exc:
        # Não imprimir credenciais nem URLs de conexão.
        print('BACKUP_FALHOU: '+(str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__),file=sys.stderr)
        sys.exit(1)
