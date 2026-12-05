from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import secrets
from fastapi import APIRouter, Request, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select, func
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.exc import IntegrityError
from itsdangerous import URLSafeSerializer, BadSignature
from .db import get_db
from .config import SECRET_KEY
from .models import RetailNetwork, ClientNetwork, NetworkBatch, NetworkBatchOrder, Client, Availability, Product, Order, OrderItem, Receivable
from .network_logic import network_choices
from .utils import today_local, tomorrow_local
from .main import require_operator, templates, base_context, flash, client_block_reason, reserved_by_product, receivable_outstanding

router=APIRouter()
signer=URLSafeSerializer(SECRET_KEY,salt='network-orders-v1')


def network_for(db, company_id, network_id):
    n=db.scalar(select(RetailNetwork).where(RetailNetwork.id==network_id,RetailNetwork.company_id==company_id))
    if not n:raise HTTPException(404,'Matriz não encontrada.')
    return n


@router.get('/admin/redes')
def networks(request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    ns=network_choices(db,op.company_id)
    branches=db.execute(select(ClientNetwork.network_id,Client).join(Client,Client.id==ClientNetwork.client_id).where(ClientNetwork.company_id==op.company_id,Client.company_id==op.company_id).order_by(Client.company_name)).all()
    return templates.TemplateResponse('networks.html',base_context(request,operator=op,networks=ns,branches=branches))


@router.post('/admin/redes')
async def save_network(request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    form=await request.form()
    name=(form.get('name') or '').strip()
    if not name or len(name)>180:raise HTTPException(400,'Informe um nome de até 180 caracteres.')
    try:network_id=int(form.get('network_id') or 0)
    except ValueError:raise HTTPException(400,'Matriz inválida.')
    n=network_for(db,op.company_id,network_id) if network_id else RetailNetwork(company_id=op.company_id)
    n.name=name;n.document=(form.get('document') or '').strip()[:30] or None
    n.contact=(form.get('contact') or '').strip()[:180] or None
    n.active=form.get('active')=='on'
    db.add(n);db.commit()
    flash(request,'Matriz salva. Vincule as filiais no cadastro interno de Clientes.')
    return RedirectResponse('/admin/redes',303)


@router.get('/admin/relatorios/redes')
def network_report(request:Request,network_id:int=0,start:date|None=None,end:date|None=None,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    start=start or today_local().replace(day=1);end=end or today_local()
    if end<start:raise HTTPException(400,'Período inválido.')
    network=network_for(db,op.company_id,network_id) if network_id else None
    orders=db.scalars(select(Order).options(joinedload(Order.client),joinedload(Order.items).joinedload(OrderItem.product)).join(ClientNetwork,ClientNetwork.client_id==Order.client_id).where(
        Order.company_id==op.company_id,ClientNetwork.company_id==op.company_id,ClientNetwork.network_id==network_id,
        Order.delivery_date>=start,Order.delivery_date<=end,Order.status.in_(('SUBMITTED','CONSIGNMENT_PENDING','CONSIGNMENT_CLOSED'))
    ).order_by(Order.client_id,Order.delivery_date)).unique().all() if network else []
    groups={}
    for o in orders:
        g=groups.setdefault(o.client_id,dict(client=o.client,orders=[],total=Decimal(0),products={}))
        g['orders'].append(o);g['total']+=o.total
        for i in o.items:
            k=(i.product_id,i.product.name,i.product.unit)
            g['products'][k]=g['products'].get(k,Decimal(0))+i.quantity
    return templates.TemplateResponse('network_report.html',base_context(request,operator=op,networks=network_choices(db,op.company_id),network=network,start=start,end=end,groups=groups,total=sum((o.total for o in orders),Decimal(0))))
