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


def order_screen(request,db,op,network_id,day,form=None,error=None,status=200):
    network=network_for(db,op.company_id,network_id) if network_id else None
    branches=db.scalars(select(Client).join(ClientNetwork,ClientNetwork.client_id==Client.id).where(
        Client.company_id==op.company_id,ClientNetwork.network_id==network_id,ClientNetwork.company_id==op.company_id
    ).order_by(Client.company_name)).all() if network else []
    avail=db.scalars(select(Availability).options(joinedload(Availability.product)).where(
        Availability.company_id==op.company_id,Availability.sale_date==day).order_by(Availability.id)).all()
    reserved=reserved_by_product(db,op.company_id,day)
    remaining={a.product_id:None if a.stock_limit is None else max(Decimal(a.stock_limit)-reserved.get(a.product_id,Decimal(0)),Decimal(0)) for a in avail}
    existing=set(db.scalars(select(Order.client_id).where(Order.company_id==op.company_id,Order.delivery_date==day,Order.status=='SUBMITTED')).all())
    token=(form or {}).get('token') or signer.dumps([op.company_id,op.id,network_id,day.isoformat(),secrets.token_urlsafe(24)])
    return templates.TemplateResponse('network_order.html',base_context(request,operator=op,networks=network_choices(db,op.company_id),network=network,branches=branches,avail=avail,remaining=remaining,existing=existing,day=day,token=token,draft=form or {},error=error),status_code=status)


@router.get('/admin/pedidos-rede')
def network_order(request:Request,network_id:int=0,target:date|None=None,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    return order_screen(request,db,op,network_id,target or tomorrow_local())


@router.post('/admin/pedidos-rede')
async def submit_network_order(request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    form=await request.form()
    try:
        cid,uid,nid,day_raw,key=signer.loads(form.get('token',''))
        day=date.fromisoformat(day_raw)
    except (BadSignature,ValueError,TypeError):raise HTTPException(400,'Formulário inválido. Reabra o pedido.')
    if (cid,uid)!=(op.company_id,op.id):raise HTTPException(403)
    network=network_for(db,cid,nid)
    previous=db.scalar(select(NetworkBatch).where(NetworkBatch.token==key,NetworkBatch.company_id==cid))
    if previous:return RedirectResponse(f'/admin/pedidos-rede/{previous.id}',303)
    def fail(message):
        db.rollback()
        return order_screen(request,db,op,nid,day,form,message,400)
    if not network.active:return fail('Matriz inativa.')
    if day<today_local():return fail('Não é permitido criar pedidos com entrega passada.')
    try:selected=sorted(set(int(v) for v in form.getlist('branch_id')))
    except ValueError:return fail('Seleção de filiais inválida.')
    if not selected:return fail('Selecione pelo menos uma filial.')
    branches=db.scalars(select(Client).join(ClientNetwork,ClientNetwork.client_id==Client.id).where(
        Client.id.in_(selected),Client.company_id==cid,ClientNetwork.company_id==cid,ClientNetwork.network_id==nid
    ).order_by(Client.id).with_for_update(of=Client)).all()
    if len(branches)!=len(selected):return fail('Há uma filial que não pertence à matriz escolhida.')
    avail=db.scalars(select(Availability).where(Availability.company_id==cid,Availability.sale_date==day).order_by(Availability.id).with_for_update()).all()
    reserved=reserved_by_product(db,cid,day)
    demand={};plans=[]
    for client in branches:
        if not client.is_active:return fail(f'{client.company_name}: cadastro inativo.')
        reason=client_block_reason(db,client)
        if reason:return fail(f'{client.company_name}: {reason}')
        if db.scalar(select(Order.id).where(Order.company_id==cid,Order.client_id==client.id,Order.delivery_date==day,Order.status=='SUBMITTED')):
            return fail(f'{client.company_name} já tem pedido nessa data. Nada foi substituído; desmarque essa filial e use o pedido existente.')
        items=[]
        for a in avail:
            raw=(form.get(f'q_{client.id}_{a.product_id}') or '').strip()
            try:q=Decimal(raw.replace(',','.')) if raw else Decimal(0)
            except InvalidOperation:return fail('Quantidade inválida.')
            if not q.is_finite() or q<0 or q!=q.to_integral_value() or q>999999999:
                return fail('Informe quantidades inteiras, não negativas e dentro do limite.')
            if q:
                price=Decimal(a.price_override if a.price_override is not None else a.product.default_price)
                total=(price*q).quantize(Decimal('.01'))
                items.append((a.product_id,q,price,total))
                demand[a.product_id]=demand.get(a.product_id,Decimal(0))+q
        if not items:return fail(f'{client.company_name}: informe pelo menos um produto.')
        total=sum((i[3] for i in items),Decimal(0))
        outstanding=sum((receivable_outstanding(r) for r in db.scalars(select(Receivable).where(Receivable.company_id==cid,Receivable.client_id==client.id)).all()),Decimal(0))
        if client.credit_limit and client.credit_limit>0 and outstanding+total>client.credit_limit:
            return fail(f'{client.company_name}: o novo pedido ultrapassa o limite de crédito.')
        plans.append((client,items,total))
    for a in avail:
        if a.stock_limit is not None and reserved.get(a.product_id,Decimal(0))+demand.get(a.product_id,Decimal(0))>a.stock_limit:
            return fail(f'{a.product.name}: a soma das filiais ultrapassa o saldo disponível.')
    batch=NetworkBatch(token=key,company_id=cid,network_id=nid,operator_id=uid,delivery_date=day)
    try:
        db.add(batch);db.flush()
        for client,items,total in plans:
            order=Order(company_id=cid,client_id=client.id,number='TMP-'+secrets.token_hex(12),delivery_date=day,status='SUBMITTED',total=total,notes=(form.get('notes') or '').strip() or None)
            db.add(order);db.flush();order.number=f'PED-{day:%Y%m%d}-{order.id:05d}'
            for pid,q,price,line in items:order.items.append(OrderItem(product_id=pid,quantity=q,unit_price=price,total=line))
            db.add(Receivable(company_id=cid,order_id=order.id,client_id=client.id,due_date=day+timedelta(days=client.payment_terms_days or 0),amount=total,amount_paid=0,status='PENDENTE'))
            db.add(NetworkBatchOrder(batch_id=batch.id,order_id=order.id))
        db.commit()
    except IntegrityError:
        db.rollback()
        previous=db.scalar(select(NetworkBatch).where(NetworkBatch.token==key,NetworkBatch.company_id==cid))
        if previous:return RedirectResponse(f'/admin/pedidos-rede/{previous.id}',303)
        return fail('Os dados mudaram durante o envio. Reabra o pedido e confira a disponibilidade.')
    return RedirectResponse(f'/admin/pedidos-rede/{batch.id}',303)


@router.get('/admin/pedidos-rede/{batch_id}')
def batch_detail(batch_id:int,request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    batch=db.scalar(select(NetworkBatch).where(NetworkBatch.id==batch_id,NetworkBatch.company_id==op.company_id))
    if not batch:raise HTTPException(404)
    orders=db.scalars(select(Order).options(joinedload(Order.client)).join(NetworkBatchOrder,NetworkBatchOrder.order_id==Order.id).where(NetworkBatchOrder.batch_id==batch.id,Order.company_id==op.company_id).order_by(Order.id)).all()
    return templates.TemplateResponse('network_batch.html',base_context(request,operator=op,batch=batch,orders=orders,network=network_for(db,op.company_id,batch.network_id)))


@router.get('/admin/relatorios/redes')
def network_report(request:Request,network_id:int=0,start:date|None=None,end:date|None=None,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    start=start or today_local().replace(day=1);end=end or today_local()
    if end<start:raise HTTPException(400,'Período inválido.')
    network=network_for(db,op.company_id,network_id) if network_id else None
    orders=db.scalars(select(Order).options(joinedload(Order.client),joinedload(Order.items).joinedload(OrderItem.product)).join(ClientNetwork,ClientNetwork.client_id==Order.client_id).where(
        Order.company_id==op.company_id,ClientNetwork.company_id==op.company_id,ClientNetwork.network_id==network_id,
        Order.delivery_date>=start,Order.delivery_date<=end,Order.status=='SUBMITTED'
    ).order_by(Order.client_id,Order.delivery_date)).unique().all() if network else []
    groups={}
    for o in orders:
        g=groups.setdefault(o.client_id,dict(client=o.client,orders=[],total=Decimal(0),products={}))
        g['orders'].append(o);g['total']+=o.total
        for i in o.items:
            k=(i.product_id,i.product.name,i.product.unit)
            g['products'][k]=g['products'].get(k,Decimal(0))+i.quantity
    return templates.TemplateResponse('network_report.html',base_context(request,operator=op,networks=network_choices(db,op.company_id),network=network,start=start,end=end,groups=groups,total=sum((o.total for o in orders),Decimal(0))))
