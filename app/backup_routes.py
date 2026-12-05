import asyncio
import hmac
import re
import secrets
from datetime import datetime
from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from . import backup_manager as manager, restore_manager
from .config import ADMIN_EMAIL, TZ
from .db import get_db

router = APIRouter(prefix='/admin/backups')


def administrator(request, db):
    from .main import require_operator
    operator = require_operator(request, db)
    # A full database dump spans companies, so restrict to the configured owner.
    if not operator or operator.role != 'ADMIN' or operator.email.lower() != ADMIN_EMAIL.lower():
        raise HTTPException(403, 'Acesso restrito ao administrador principal.')
    return operator


def csrf(request, token):
    expected = request.session.get('backup_csrf', '')
    if not expected or not hmac.compare_digest(expected, token):
        raise HTTPException(403, 'Confirmação inválida. Atualize a página.')


@router.get('')
def page(request: Request, db=Depends(get_db)):
    from .main import templates, base_context
    operator = administrator(request, db)
    token = request.session.setdefault('backup_csrf', secrets.token_urlsafe(32))
    config, rows, status, error = manager.DEFAULTS.copy(), [], {}, None
    restore_status = {}
    try:
        root = manager.folder()
        config, rows = manager.settings(root), manager.history(root)
        status = manager.read_json(root / 'status.json', {})
        restore_status = manager.read_json(root / 'restore-status.json', {})
        if restore_status.get('state') == 'running':
            with manager.lock(root) as acquired:
                if acquired:
                    restore_status.update(state='error', message='Execução interrompida; confira o destino antes de tentar novamente.')
        if status.get('state') == 'running':
            with manager.lock(root) as acquired:
                if acquired:
                    status.update(state='error', message='Execução interrompida ou não concluída. Faça novo backup.')
    except Exception as exc:
        error = str(exc) if type(exc) is RuntimeError else 'Não foi possível ler o volume de backup.'
    return templates.TemplateResponse(request=request, name='backups.html', context=base_context(request, operator=operator, token=token, config=config, backups=rows, status=status, error=error, diagnostics=manager.diagnostics(), restore_status=restore_status, restore_configured=restore_manager.target_configured()))


@router.post('/configurar')
def configure(request: Request, token: str=Form(...), hour: str=Form(...), enabled: str=Form('0'), db=Depends(get_db)):
    administrator(request, db); csrf(request, token)
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', hour):
        raise HTTPException(400, 'Horário inválido.')
    root = manager.folder()
    with manager.lock(root) as acquired:
        if not acquired: raise HTTPException(409, 'Backup em andamento.')
        manager.write_json(root / 'settings.json', {'enabled':enabled=='1','hour':hour})
    return RedirectResponse('/admin/backups',303)


@router.post('/executar')
def execute(request: Request, tasks: BackgroundTasks, token: str=Form(...), db=Depends(get_db)):
    operator = administrator(request, db); csrf(request, token)
    manager.folder()
    tasks.add_task(manager.run, f'{operator.name} (#{operator.id})')
    return RedirectResponse('/admin/backups',303)


@router.get('/baixar/{name}')
def download(name: str, request: Request, db=Depends(get_db)):
    administrator(request, db)
    if not manager.NAME.fullmatch(name): raise HTTPException(404)
    root = manager.folder()
    path = root / name
    if not path.is_file() or not (root / (name+'.json')).is_file(): raise HTTPException(404)
    return FileResponse(path, filename=name, media_type='application/octet-stream', headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})


@router.post('/restaurar')
def restore(request: Request, tasks: BackgroundTasks, token: str=Form(...), name: str=Form(...), confirmation: str=Form(...), db=Depends(get_db)):
    operator = administrator(request, db); csrf(request, token)
    if confirmation != 'RESTAURAR EM BANCO SEPARADO':
        raise HTTPException(400, 'Confirmação incorreta.')
    try:
        restore_manager.target_env()
        restore_manager.verified_file(manager.folder(), name)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from None
    tasks.add_task(restore_manager.restore, name, f'{operator.name} (#{operator.id})')
    return RedirectResponse('/admin/backups',303)


async def worker():
    while True:
        try:
            if await asyncio.to_thread(manager.due, manager.folder(), datetime.now(TZ)):
                await asyncio.to_thread(manager.run)
        except Exception:
            pass  # Misconfiguration is visible on the backup page; never stop order processing.
        await asyncio.sleep(60)
