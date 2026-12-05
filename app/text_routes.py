import json,secrets
from datetime import date,timedelta
from decimal import Decimal
from fastapi import APIRouter,Request,Depends,Form,HTTPException
from fastapi.responses import RedirectResponse
from itsdangerous import URLSafeSerializer,BadSignature
from sqlalchemy import select
from sqlalchemy.orm import Session,joinedload
from sqlalchemy.exc import IntegrityError
from .db import get_db
from .config import SECRET_KEY
from .models import Client,Product,Availability,Order,OrderItem,Receivable,TextImport,ClientNetwork
from .utils import today_local,tomorrow_local
from .network_logic import network_choices
from .text_parser import parse_orders,match_name,document
from .main import require_operator,templates,base_context,client_block_reason,reserved_by_product,receivable_outstanding

router=APIRouter()
signer=URLSafeSerializer(SECRET_KEY,salt='text-import-v1')


def screen(request,db,op,source='',day=None,network_id=0,errors=None,preview=None,token=None,status=200):
    return templates.TemplateResponse('text_import.html',base_context(request,operator=op,source=source,day=day or tomorrow_local(),network_id=network_id,networks=network_choices(db,op.company_id),errors=errors or [],preview=preview or [],token=token),status_code=status)


def validate_plans(db,company_id,day,plans,lock=False,prices=None):
    errors=[];result=[];demand={}
    if day<today_local():errors.append('Não é permitido criar pedidos para uma data passada.')
    ids=[p['client_id'] for p in plans]
    query=select(Client).where(Client.company_id==company_id,Client.id.in_(ids)).order_by(Client.id)
    if lock:query=query.with_for_update()
    clients={c.id:c for c in db.scalars(query).all()}
    aq=select(Availability).where(Availability.company_id==company_id,Availability.sale_date==day).order_by(Availability.id)
    if lock:aq=aq.with_for_update()
    avail={a.product_id:a for a in db.scalars(aq).all()}
    reserved=reserved_by_product(db,company_id,day)
    for plan in plans:
        client=clients.get(plan['client_id'])
        if not client:errors.append('Cliente não encontrado nesta empresa.');continue
        name=client.trade_name or client.company_name
        if not client.is_active:errors.append(f'{name}: cliente inativo.')
        reason=client_block_reason(db,client)
        if reason:errors.append(f'{name}: {reason}')
        existing=db.scalar(select(Order.id).where(Order.company_id==company_id,Order.client_id==client.id,Order.delivery_date==day,Order.status=='SUBMITTED'))
        if existing:errors.append(f'{name}: já tem pedido para esta entrega. Nenhum pedido existente será substituído.')
        items=[];total=Decimal(0)
        for pid,q in plan['items']:
            a=avail.get(pid)
            product=db.get(Product,pid)
            label=product.name if product and product.company_id==company_id else 'Produto não encontrado'
            if not a or not product or product.company_id!=company_id or not product.is_active:
                errors.append(f'{name} — {label}: não disponível em {day:%d/%m/%Y}.');continue
            price=Decimal(a.price_override if a.price_override is not None else product.default_price)
            if prices is not None and str(price)!=prices.get(str(pid)):errors.append(f'{label}: preço mudou desde a prévia. Analise novamente.')
            line=(price*q).quantize(Decimal('.01'));total+=line
            items.append(dict(id=pid,name=label,quantity=q,unit=product.unit,price=price,total=line))
            demand[pid]=demand.get(pid,0)+q
        outstanding=sum((receivable_outstanding(r) for r in db.scalars(select(Receivable).where(Receivable.company_id==company_id,Receivable.client_id==client.id)).all()),Decimal(0))
        if client.credit_limit and client.credit_limit>0 and outstanding+total>client.credit_limit:errors.append(f'{name}: limite de crédito insuficiente.')
        result.append(dict(client=client,items=items,total=total))
    for pid,amount in demand.items():
        a=avail[pid]
        if a.stock_limit is not None:
            saldo=max(Decimal(a.stock_limit)-reserved.get(pid,Decimal(0)),Decimal(0))
            if amount>saldo:
                state='estoque esgotado' if saldo==0 else 'saldo insuficiente'
                errors.append(f'{a.product.name}: {state}; solicitado no conjunto das lojas: {amount}; saldo: {saldo} {a.product.unit}.')
    return result,errors


@router.get('/admin/importar-texto')
def import_get(request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    return screen(request,db,op)


@router.post('/admin/importar-texto/analisar')
async def analyze(request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    form=await request.form();source=form.get('source','')
    try:day=date.fromisoformat(form.get('target',''));network_id=int(form.get('network_id') or 0)
    except (ValueError,TypeError):raise HTTPException(400,'Data ou matriz inválida.')
    query=select(Client).where(Client.company_id==op.company_id)
    if network_id:
        allowed={n.id for n in network_choices(db,op.company_id)}
        if network_id not in allowed:raise HTTPException(400,'Matriz inválida.')
        query=query.join(ClientNetwork,ClientNetwork.client_id==Client.id).where(ClientNetwork.company_id==op.company_id,ClientNetwork.network_id==network_id)
    clients=db.scalars(query).all()
    products=db.scalars(select(Product).where(Product.company_id==op.company_id)).all()
    blocks,errors=parse_orders(source)
    plans=[];seen=set()
    for b in blocks:
        matches=[c for c in clients if document(c.document or '')==b['cnpj']] if b['cnpj'] else match_name(b['heading'],clients,['trade_name','company_name'])
        if len(matches)!=1:
            errors.append(f"{b['heading']}: cliente {'não encontrado' if not matches else 'ambíguo; use o CNPJ ou filtre a matriz'}.");continue
        c=matches[0]
        if b['cnpj'] and len(document(b['heading']))!=14:
            heading_matches=match_name(b['heading'],clients,['trade_name','company_name'])
            if c not in heading_matches:
                errors.append(f"{b['heading']}: o nome e o CNPJ não identificam o mesmo cliente. Confira o bloco.")
                continue
        if c.id in seen:errors.append(f'{b["heading"]}: cliente repetido no texto. Junte os itens em um único bloco.');continue
        seen.add(c.id);items={}
        for q,name,line in b['items']:
            found=match_name(name,products,['name'])
            if len(found)!=1:
                errors.append(f'Linha {line} — {b["heading"]}: produto "{name}" '+('não encontrado. Use o nome do cadastro.' if not found else 'ambíguo no cadastro.'))
                continue
            pid=found[0].id;items[pid]=items.get(pid,0)+q
        if items:plans.append(dict(client_id=c.id,items=list(items.items())))
    preview,validation=validate_plans(db,op.company_id,day,plans);errors+=validation
    token=None
    if not errors and preview:
        prices={str(i['id']):str(i['price']) for row in preview for i in row['items']}
        token=signer.dumps(dict(company=op.company_id,operator=op.id,day=day.isoformat(),plans=plans,prices=prices,key=secrets.token_urlsafe(24)))
    # Validation must not persist any state, including receivable status refreshes.
    db.rollback()
    return screen(request,db,op,source,day,network_id,errors,preview,token)


@router.post('/admin/importar-texto/confirmar')
def confirm(request:Request,token:str=Form(...),db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    try:data=signer.loads(token)
    except BadSignature:raise HTTPException(400,'Prévia inválida. Analise novamente.')
    if (data['company'],data['operator'])!=(op.company_id,op.id):raise HTTPException(403)
    previous=db.scalar(select(TextImport).where(TextImport.token==data['key'],TextImport.company_id==op.company_id))
    if previous:return RedirectResponse(f'/admin/importar-texto/resultado/{previous.id}',303)
    day=date.fromisoformat(data['day'])
    preview,errors=validate_plans(db,op.company_id,day,data['plans'],True,data['prices'])
    if errors:
        db.rollback()
        return templates.TemplateResponse('text_import_error.html',base_context(request,operator=op,errors=errors),status_code=409)
    record=TextImport(token=data['key'],company_id=op.company_id,operator_id=op.id,delivery_date=day,order_ids='[]')
    try:
        db.add(record);db.flush();ids=[]
        for row in preview:
            c=row['client']
            o=Order(company_id=op.company_id,client_id=c.id,number='TMP-'+secrets.token_hex(12),delivery_date=day,status='SUBMITTED',total=row['total'])
            db.add(o);db.flush();o.number=f'PED-{day:%Y%m%d}-{o.id:05d}';ids.append(o.id)
            for item in row['items']:o.items.append(OrderItem(product_id=item['id'],quantity=item['quantity'],unit_price=item['price'],total=item['total']))
            db.add(Receivable(company_id=op.company_id,client_id=c.id,order_id=o.id,amount=o.total,amount_paid=0,status='PENDENTE',due_date=day+timedelta(days=c.payment_terms_days or 0)))
        record.order_ids=json.dumps(ids);db.commit()
    except IntegrityError:
        db.rollback()
        previous=db.scalar(select(TextImport).where(TextImport.token==data['key'],TextImport.company_id==op.company_id))
        if previous:return RedirectResponse(f'/admin/importar-texto/resultado/{previous.id}',303)
        raise HTTPException(409,'Os dados mudaram. Analise novamente; nenhum pedido deste envio foi salvo.')
    return RedirectResponse(f'/admin/importar-texto/resultado/{record.id}',303)


@router.get('/admin/importar-texto/resultado/{import_id}')
def result(import_id:int,request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    record=db.scalar(select(TextImport).where(TextImport.id==import_id,TextImport.company_id==op.company_id))
    if not record:raise HTTPException(404)
    orders=db.scalars(select(Order).options(joinedload(Order.client)).where(Order.company_id==op.company_id,Order.id.in_(json.loads(record.order_ids)))).all()
    return templates.TemplateResponse('text_import_result.html',base_context(request,operator=op,record=record,orders=orders))
