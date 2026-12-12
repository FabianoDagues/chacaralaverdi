"""Consignação: entregas, apuração única e fechamento atômico, sem converter dados legados."""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import json
import secrets
from types import SimpleNamespace
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from itsdangerous import URLSafeSerializer, BadSignature
from .db import get_db
from .config import SECRET_KEY
from .models import (RetailNetwork, ClientNetwork, Client, Product, Availability, Order, OrderItem,
                     Receivable, ConsignmentDelivery, ConsignmentSettlement, OrderDeletionLog)
from .network_logic import network_choices
from .consignment_analysis import delivery_suggestions, losses_by_client, DAYS, INCREASE, consignment_dashboard, dashboard_chart
from .utils import today_local, tomorrow_local
from .main import require_operator, templates, base_context, flash, reserved_by_product, client_block_reason, DELIVERY_STATUSES

router = APIRouter()
signer = URLSafeSerializer(SECRET_KEY, salt='consignment-v414')
D = Decimal


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


def integer(raw):
    try:
        value = D(str(raw).strip().replace(',', '.'))
    except (InvalidOperation, ValueError):
        raise ValueError('Informe uma quantidade inteira em todos os produtos, inclusive zero quando não vendeu.')
    if not value.is_finite() or value < 0 or value != value.to_integral_value() or value > 999999999:
        raise ValueError('As quantidades devem ser inteiras, não negativas e dentro do limite.')
    return int(value)


def signed(raw, op, action):
    try:
        data = signer.loads(raw)
        if data['company'] != op.company_id or data['operator'] != op.id or data['action'] != action:
            raise ValueError()
        return data
    except (BadSignature, ValueError, KeyError, TypeError):
        raise HTTPException(400, 'Formulário inválido. Reabra a tela e tente novamente.')


def token(op, action, **values):
    return signer.dumps(dict(company=op.company_id, operator=op.id, action=action, **values))


def network_for(db, op, nid, lock=False):
    q = select(RetailNetwork).where(RetailNetwork.id == nid, RetailNetwork.company_id == op.company_id)
    if lock:
        q = q.with_for_update()
    n = db.scalar(q)
    if not n:
        raise HTTPException(404, 'Matriz não encontrada.')
    return n


def render(request, op, template, **values):
    return templates.TemplateResponse(template, base_context(request, operator=op, **values))


def existing_delivery(db, company_id, branch_id, day):
    return db.scalar(select(Order).where(Order.company_id==company_id, Order.client_id==branch_id,
        Order.delivery_date==day, Order.status.in_(DELIVERY_STATUSES)).order_by(Order.id))


def editable_delivery(db, order, nid):
    link = db.get(ConsignmentDelivery, order.id) if order else None
    return bool(link and link.network_id==nid and link.settlement_id is None and order.status=='CONSIGNMENT_PENDING' and order.receivable is None)


def delivery_screen(request, db, op, nid, branch_id, day, draft=None, error=None):
    n = network_for(db, op, nid) if nid else None
    branches = db.scalars(select(Client).join(ClientNetwork, ClientNetwork.client_id == Client.id).where(
        Client.company_id == op.company_id, ClientNetwork.company_id == op.company_id,
        ClientNetwork.network_id == nid).order_by(Client.company_name)).all() if n else []
    client = next((c for c in branches if c.id == branch_id), None)
    if branch_id and not client:
        raise HTTPException(400, 'A filial não pertence à matriz selecionada.')
    avail = db.scalars(select(Availability).join(Product).options(joinedload(Availability.product)).where(
        Availability.company_id == op.company_id, Availability.sale_date == day,
        Product.company_id == op.company_id, Product.is_active == True).order_by(Product.category, Product.name)).all() if client else []
    active_ids = {a.product_id for a in avail}
    existing = existing_delivery(db, op.company_id, branch_id, day) if client else None
    editable = editable_delivery(db, existing, nid)
    if editable:
        by_pid = {a.product_id:a for a in avail}
        for item in existing.items:
            a = by_pid.get(item.product_id)
            if a:
                # Render saved price without modifying the availability row.
                by_pid[item.product_id] = SimpleNamespace(product_id=item.product_id, product=item.product,
                    stock_limit=a.stock_limit, price_override=item.unit_price)
            else:
                by_pid[item.product_id] = SimpleNamespace(product_id=item.product_id, product=item.product,
                    stock_limit=item.quantity, price_override=item.unit_price)
        avail = list(by_pid.values())
        if draft is None:
            draft = {f'qty_{i.product_id}':str(int(i.quantity)) for i in existing.items}
            draft['notes'] = existing.notes or ''
    reserved = reserved_by_product(db, op.company_id, day, existing.id if editable else None)
    remaining = {a.product_id: max(D(a.stock_limit) - reserved.get(a.product_id, D(0)), D(0)) for a in avail if a.stock_limit is not None}
    if editable:
        for item in existing.items:
            if item.product_id not in active_ids:
                remaining[item.product_id] = item.quantity
    deliveries = db.scalars(select(Order).join(ConsignmentDelivery, ConsignmentDelivery.order_id == Order.id).where(
        Order.company_id == op.company_id, ConsignmentDelivery.network_id == nid).order_by(Order.id.desc()).limit(30)).all() if n else []
    suggestions = delivery_suggestions(db, op.company_id, client.id, day, active_ids, today_local()) if client else {}
    return render(request, op, 'consignment_delivery.html', suggestions=suggestions, suggestion_day=DAYS[day.weekday()], suggestion_increase=INCREASE[day.weekday()], networks=network_choices(db, op.company_id), network=n,
                  branches=branches, client=client, day=day, avail=avail, remaining=remaining, draft=draft or {}, error=error, existing=existing, editable=editable,
                  delete_token=token(op, "delete", order=existing.id, revision=existing.print_revision) if editable else None,
                  delivery_settlements={l.order_id:l.settlement_id for l in db.scalars(select(ConsignmentDelivery).where(ConsignmentDelivery.company_id==op.company_id, ConsignmentDelivery.network_id==nid)).all()} if n else {}, deliveries=deliveries, token=token(op, 'delivery', network=nid, branch=branch_id, day=str(day), key=secrets.token_urlsafe(24), order=existing.id if editable else None, revision=existing.print_revision if editable else None))


@router.get('/admin/consignacao/entregas')
def delivery_get(request: Request, network_id: int = 0, branch_id: int = 0, target: date | None = None, db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    return delivery_screen(request, db, op, network_id, branch_id, target or tomorrow_local())


@router.post('/admin/consignacao/entregas')
async def delivery_post(request: Request, db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    form = await request.form()
    data = signed(form.get('token', ''), op, 'delivery')
    day = date.fromisoformat(data['day']); nid = data['network']; cid = data['branch']
    network = network_for(db, op, nid, lock=True)
    previous = db.scalar(select(ConsignmentDelivery).where(ConsignmentDelivery.company_id == op.company_id, ConsignmentDelivery.token == data['key']))
    if previous and not data.get('order'):
        return RedirectResponse(f'/admin/pedidos/{previous.order_id}', 303)
    def fail(message):
        db.rollback()
        response = delivery_screen(request, db, op, nid, cid, day, form, message)
        response.status_code = 400
        return response
    if not network.active or (day < today_local() and not data.get('order')):
        return fail('Matriz inativa ou data de entrega passada.')
    # All delivery/settlement writes lock the matrix before clients/availability.
    client = db.scalar(select(Client).join(ClientNetwork, ClientNetwork.client_id == Client.id).where(
        Client.id == cid, Client.company_id == op.company_id, ClientNetwork.company_id == op.company_id,
        ClientNetwork.network_id == nid).with_for_update(of=Client))
    if not client:
        return fail('Filial inválida para esta matriz.')
    reason = client_block_reason(db, client)
    if not client.is_active or reason:
        return fail(reason or 'Filial inativa.')
    avail = db.scalars(select(Availability).where(Availability.company_id == op.company_id, Availability.sale_date == day).order_by(Availability.id).with_for_update()).all()
    existing = existing_delivery(db, op.company_id, cid, day)
    if data.get('order'):
        if not existing or existing.id != data['order'] or not editable_delivery(db, existing, nid):
            return fail('Esta entrega não está mais disponível para edição. Pedidos fechados e pedidos normais são preservados.')
        if existing.print_revision != data.get('revision'):
            raise HTTPException(409, 'A entrega foi alterada em outra tela. Reabra o pedido para conferir as quantidades atuais.')
    elif existing:
        return fail('Já existe pedido nessa data. Selecione novamente a filial para carregar o pedido atualizado.')
    reserved = reserved_by_product(db, op.company_id, day, existing.id if existing else None)
    old_items = {i.product_id:i for i in existing.items} if existing else {}
    valid_ids = {a.product_id for a in avail} | set(old_items)
    try:
        for key, value in form.items():
            if key.startswith('qty_') and integer(value or '0') and int(key[4:]) not in valid_ids:
                raise ValueError('Um produto deixou de estar disponível. Recarregue a tela.')
        items = []
        for a in avail:
            q = integer(form.get(f'qty_{a.product_id}', '0') or '0')
            if not q:
                continue
            old = old_items.get(a.product_id)
            if not a.product.is_active or a.product.company_id != op.company_id:
                if not old or q > old.quantity:
                    raise ValueError(f'{a.product.name}: produto inativo; só é permitido manter ou reduzir a quantidade anterior.')
            if a.stock_limit is not None and reserved.get(a.product_id, D(0)) + q > a.stock_limit:
                raise ValueError(f'{a.product.name}: estoque insuficiente para a quantidade solicitada.')
            price = D(old.unit_price if old else (a.price_override if a.price_override is not None else a.product.default_price))
            if price < 0:
                raise ValueError('O preço não pode ser negativo. Confira a disponibilidade.')
            items.append((a.product_id, q, price, (price * q).quantize(D('.01'))))
        available_ids = {a.product_id for a in avail}
        for pid, old in old_items.items():
            if pid in available_ids:
                continue
            q = integer(form.get(f'qty_{pid}', '0') or '0')
            if q > old.quantity:
                raise ValueError(f'{old.product.name}: indisponível; só é permitido manter ou reduzir a quantidade anterior.')
            if q:
                items.append((pid,q,old.unit_price,(q*old.unit_price).quantize(D('.01'))))
        if sum((i[3] for i in items), D(0)) > D('9999999999.99'):
            raise ValueError('O total ultrapassa o limite monetário permitido.')
        if not items:
            raise ValueError('Informe pelo menos um produto.')
    except (ValueError, InvalidOperation) as exc:
        return fail(str(exc))
    order = existing or Order(company_id=op.company_id, client_id=cid, number='TMP-' + secrets.token_hex(12),
                  delivery_date=day, status='CONSIGNMENT_PENDING', notes=(form.get('notes') or '').strip() or None,
                  total=sum((i[3] for i in items), D(0)))
    try:
        if existing:
            order.items.clear(); db.flush()
            order.print_revision += 1
            order.total = sum((i[3] for i in items), D(0))
            order.notes = (form.get('notes') or '').strip() or None
        else:
            db.add(order); db.flush(); order.number = f'CON-{day:%Y%m%d}-{order.id:05d}' 
        for pid, q, price, amount in items:
            order.items.append(OrderItem(product_id=pid, quantity=q, unit_price=price, total=amount))
        if not existing:
            db.add(ConsignmentDelivery(order_id=order.id, company_id=op.company_id, network_id=nid, operator_id=op.id, token=data['key']))
        db.commit()
    except IntegrityError:
        db.rollback()
        return fail('Envio já processado ou dados alterados. Confira as entregas registradas antes de tentar novamente.')
    flash(request, f'Entrega {order.number} registrada para {client.trade_name or client.company_name}. Escolha outra filial para continuar. Cobrança somente no fechamento.')
    return RedirectResponse(f'/admin/consignacao/entregas?network_id={nid}&target={day}', 303)


def pending(db, op, nid, cutoff):
    orders = db.scalars(select(Order).options(joinedload(Order.client), joinedload(Order.items).joinedload(OrderItem.product)).join(
        ConsignmentDelivery, ConsignmentDelivery.order_id == Order.id).where(
        Order.company_id == op.company_id, ConsignmentDelivery.company_id == op.company_id,
        ConsignmentDelivery.network_id == nid, ConsignmentDelivery.settlement_id.is_(None),
        Order.status == 'CONSIGNMENT_PENDING', Order.delivery_date <= cutoff
    ).order_by(Order.delivery_date, Order.id)).unique().all()
    # Canonical persisted input: prices, quantities and original delivery IDs; no live names in fingerprint.
    source = [[o.id, o.client_id, str(o.delivery_date), [[i.id, i.product_id, str(i.quantity), str(i.unit_price)] for i in sorted(o.items, key=lambda x: x.id)]] for o in orders]
    groups = {}
    for o in orders:
        branch = groups.setdefault(o.client_id, dict(id=o.client_id, name=o.client.trade_name or o.client.company_name,
                  document=o.client.document or '', products={}))
        for i in o.items:
            p = branch['products'].setdefault(i.product_id, dict(id=i.product_id, name=i.product.name, unit=i.product.unit, delivered=0, lots=[]))
            p['delivered'] += int(i.quantity)
            p['lots'].append(dict(order=o.id, item=i.id, number=o.number, day=str(o.delivery_date), quantity=int(i.quantity), price=str(i.unit_price)))
    return orders, source, list(groups.values())


@router.get('/admin/consignacao/apuracao')
def count_get(request: Request, network_id: int = 0, cutoff: date | None = None, restore_id: int = 0, db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    cutoff = cutoff or today_local()
    n = network_for(db, op, network_id) if network_id else None
    orders, source, branches = pending(db, op, network_id, cutoff) if n else ([], [], [])
    draft = db.scalar(select(ConsignmentSettlement).where(ConsignmentSettlement.company_id == op.company_id,
        ConsignmentSettlement.network_id == network_id, ConsignmentSettlement.status == 'PREVIA')) if n else None
    history = [(h, json.loads(h.snapshot)) for h in db.scalars(select(ConsignmentSettlement).where(ConsignmentSettlement.company_id==op.company_id, ConsignmentSettlement.network_id==network_id, ConsignmentSettlement.cutoff<=cutoff).order_by(ConsignmentSettlement.id.desc())).all()] if n else []
    values = {}; recovered = False; recovery_changed = False
    if restore_id:
        previous = settlement_for(db, op, restore_id)
        if previous.network_id != network_id or previous.cutoff != cutoff or previous.status != 'DESCARTADO':
            raise HTTPException(400, 'Esta apuração não corresponde à matriz e à data selecionadas ou não está disponível para correção.')
        saved = json.loads(previous.snapshot)
        values = {f"sold_{b['id']}_{p['id']}": str(p['sold']) for b in saved['branches'] for p in b['products']}
        recovered = True
        recovery_changed = digest(saved['source']) != digest(source)
    return render(request, op, 'consignment_count.html', networks=network_choices(db, op.company_id), network=n,
                  cutoff=cutoff, branches=branches, pending_count=len(orders), draft=draft,
                  history=history, values=values, recovered=recovered, recovery_changed=recovery_changed,
                  token=token(op, 'count', network=network_id, cutoff=str(cutoff), fingerprint=digest(source)))


@router.post('/admin/consignacao/apuracao')
async def count_post(request: Request, db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    form = await request.form(); data = signed(form.get('token', ''), op, 'count')
    n = network_for(db, op, data['network'], lock=True)
    draft = db.scalar(select(ConsignmentSettlement).where(ConsignmentSettlement.company_id == op.company_id,
        ConsignmentSettlement.network_id == n.id, ConsignmentSettlement.status == 'PREVIA'))
    if draft:
        return RedirectResponse(f'/admin/consignacao/fechamentos/{draft.id}', 303)
    cutoff = date.fromisoformat(data['cutoff'])
    orders, source, branches = pending(db, op, n.id, cutoff)
    if digest(source) != data['fingerprint'] or not orders:
        raise HTTPException(409, 'As entregas pendentes mudaram. Reabra a apuração antes de informar os vendidos.')
    total = D(0)
    try:
        for branch in branches:
            subtotal = D(0)
            branch['products'] = list(branch['products'].values())
            for p in branch['products']:
                sold = integer(form.get(f'sold_{branch["id"]}_{p["id"]}', ''))
                if sold > p['delivered']:
                    raise ValueError(f'{branch["name"]} / {p["name"]}: vendido não pode ser maior que entregue.')
                p['sold'] = sold; p['loss'] = p['delivered'] - sold
                remaining = sold; amount = D(0)
                for lot in p['lots']:
                    lot['sold'] = min(remaining, lot['quantity']); remaining -= lot['sold']
                    lot['loss'] = lot['quantity'] - lot['sold']
                    value = (lot['sold'] * D(lot['price'])).quantize(D('.01'))
                    lot['total'] = str(value); amount += value
                p['total'] = str(amount); subtotal += amount
            if subtotal > D('9999999999.99'):
                raise ValueError('O total da filial ultrapassa o limite monetário permitido. Apure um período menor.')
            branch['total'] = str(subtotal); total += subtotal
    except ValueError as exc:
        # Preserve entered values when validation fails.
        _, _, refreshed = pending(db, op, n.id, cutoff)
        response = render(request, op, 'consignment_count.html', error=str(exc), values=form, networks=network_choices(db,op.company_id), network=n, cutoff=cutoff, branches=refreshed, pending_count=len(orders), draft=None, token=form.get('token'))
        response.status_code = 400
        return response
    snapshot = dict(matrix=n.name, document=n.document or '', source=source, branches=branches, total=str(total),
                    first_day=str(orders[0].delivery_date), cutoff=str(cutoff), operator=op.name)
    closing = ConsignmentSettlement(company_id=op.company_id, network_id=n.id, operator_id=op.id, cutoff=cutoff, snapshot=packed(snapshot))
    db.add(closing); db.commit()
    return RedirectResponse(f'/admin/consignacao/fechamentos/{closing.id}', 303)


def settlement_for(db, op, sid):
    s = db.scalar(select(ConsignmentSettlement).where(ConsignmentSettlement.id == sid, ConsignmentSettlement.company_id == op.company_id))
    if not s:
        raise HTTPException(404)
    return s


@router.get('/admin/consignacao/fechamentos')
def closing_list(request: Request, network_id: int = 0, start: date | None = None, end: date | None = None, db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    q = select(ConsignmentSettlement).where(ConsignmentSettlement.company_id == op.company_id)
    if network_id:
        network_for(db, op, network_id); q = q.where(ConsignmentSettlement.network_id == network_id)
    if start:
        q = q.where(ConsignmentSettlement.cutoff >= start)
    if end:
        q = q.where(ConsignmentSettlement.cutoff <= end)
    if start and end and end < start:
        raise HTTPException(400, 'Período inválido.')
    rows = [(s, json.loads(s.snapshot)) for s in db.scalars(q.order_by(ConsignmentSettlement.id.desc())).all()]
    return render(request, op, 'consignment_list.html', rows=rows, networks=network_choices(db, op.company_id), network_id=network_id, start=start, end=end)


@router.get('/admin/consignacao/fechamentos/{sid}')
def closing_detail(sid: int, request: Request, db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    s = settlement_for(db, op, sid)
    return render(request, op, 'consignment_closing.html', closing=s, report=json.loads(s.snapshot),
                  token=token(op, 'close', settlement=s.id))


@router.post('/admin/consignacao/fechamentos/{sid}/confirmar')
async def closing_confirm(sid: int, request: Request, db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    form = await request.form(); data = signed(form.get('token', ''), op, 'close')
    if data['settlement'] != sid:
        raise HTTPException(400)
    initial = settlement_for(db, op, sid)
    network_for(db, op, initial.network_id, lock=True)
    # Refresh after acquiring the lock: concurrent confirmations must see FECHADO.
    db.refresh(initial); s = initial
    if s.status == 'FECHADO':
        return RedirectResponse(f'/admin/consignacao/fechamentos/{sid}', 303)
    if s.status != 'PREVIA':
        raise HTTPException(409, 'Esta prévia foi descartada.')
    report = json.loads(s.snapshot)
    orders, source, _ = pending(db, op, s.network_id, s.cutoff)
    if digest(source) != digest(report['source']):
        raise HTTPException(409, 'As entregas mudaram após a apuração. Descarte a prévia e refaça a apuração. Nenhuma cobrança foi criada.')
    for branch in report['branches']:
        client = db.scalar(select(Client).where(Client.id == branch['id'], Client.company_id == op.company_id).with_for_update())
        if not client:
            raise HTTPException(409, 'Cadastro da filial não encontrado.')
        amount = D(branch['total'])
        if not any(p['sold'] for p in branch['products']):
            continue
        # A billing document per branch keeps the existing receivable/receipt flow intact.
        sale = Order(company_id=op.company_id, client_id=client.id, number='TMP-' + secrets.token_hex(12),
                     delivery_date=today_local(), status='CONSIGNMENT_SALE', total=amount,
                     notes=f'Fechamento consignado {sid}. Entregas até {s.cutoff:%d/%m/%Y}. Não separar produtos novamente.')
        db.add(sale); db.flush(); sale.number = f'FEC-{sid:05d}-{client.id:05d}'
        for p in branch['products']:
            for lot in p['lots']:
                if lot['sold']:
                    sale.items.append(OrderItem(product_id=p['id'], quantity=lot['sold'], unit_price=D(lot['price']), total=D(lot['total'])))
        branch['billing_order_id'] = sale.id; branch['billing_number'] = sale.number
        if amount > 0:
            receivable = Receivable(company_id=op.company_id, order_id=sale.id, client_id=client.id,
                due_date=today_local() + timedelta(days=client.payment_terms_days or 0), amount=amount, amount_paid=0,
                status='PENDENTE', notes=f'Fechamento consignado {sid}')
            db.add(receivable); db.flush(); branch['receivable_id'] = receivable.id
    for o in orders:
        o.status = 'CONSIGNMENT_CLOSED'
        delivery = db.get(ConsignmentDelivery, o.id); delivery.settlement_id = s.id
    s.status = 'FECHADO'; s.closed_at = datetime.utcnow(); report['closed_by'] = op.name
    s.snapshot = packed(report)
    db.commit()
    flash(request, 'Fechamento confirmado. Cobranças geradas uma vez por filial, somente pelos produtos vendidos.')
    return RedirectResponse(f'/admin/consignacao/fechamentos/{sid}', 303)


@router.post('/admin/consignacao/fechamentos/{sid}/descartar')
async def closing_discard(sid: int, request: Request, db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    form = await request.form(); data = signed(form.get('token', ''), op, 'close')
    if data['settlement'] != sid:
        raise HTTPException(400)
    s = settlement_for(db, op, sid); network_for(db, op, s.network_id, lock=True); db.refresh(s)
    if s.status != 'PREVIA':
        raise HTTPException(409, 'Só é possível descartar uma prévia ainda não confirmada.')
    s.status = 'DESCARTADO'; db.commit()
    return RedirectResponse(f'/admin/consignacao/apuracao?network_id={s.network_id}&cutoff={s.cutoff}&restore_id={s.id}', 303)


@router.post('/admin/consignacao/entregas/{order_id}/excluir')
async def delete_delivery(order_id:int, request:Request, db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    form=await request.form(); data=signed(form.get('token',''),op,'delete')
    if data.get('order')!=order_id or form.get('confirmation')!='yes':
        raise HTTPException(400,'Confirme a exclusão do pedido.')
    link=db.scalar(select(ConsignmentDelivery).where(ConsignmentDelivery.order_id==order_id,ConsignmentDelivery.company_id==op.company_id))
    if not link:raise HTTPException(404)
    network_for(db,op,link.network_id,lock=True)
    order=db.get(Order,order_id);db.refresh(order);db.refresh(link)
    if order.status=='CONSIGNMENT_DELETED':
        return RedirectResponse('/admin/consignacao/exclusoes',303)
    if not editable_delivery(db,order,link.network_id):
        raise HTTPException(409,'Entrega fechada ou com cobrança não pode ser excluída.')
    if order.print_revision!=data.get('revision'):
        raise HTTPException(409,'O pedido foi alterado. Reabra e confira antes de excluir.')
    # Logical deletion keeps the complete historical record; excluded statuses reserve no stock.
    snapshot=dict(number=order.number,branch=order.client.trade_name or order.client.company_name,
        client_id=order.client_id,day=str(order.delivery_date),total=str(order.total),notes=order.notes,
        items=[dict(product_id=i.product_id,name=i.product.name,quantity=str(i.quantity),price=str(i.unit_price),total=str(i.total)) for i in order.items])
    db.add(OrderDeletionLog(company_id=op.company_id,order_id=order.id,operator_id=op.id,
        operator_name=op.name,snapshot=packed(snapshot)))
    order.status='CONSIGNMENT_DELETED';order.print_revision+=1
    db.commit()
    flash(request,'Entrega excluída. Estoque liberado e exclusão registrada no histórico.')
    return RedirectResponse(f'/admin/consignacao/entregas?network_id={link.network_id}&branch_id={order.client_id}&target={order.delivery_date}',303)


@router.get('/admin/consignacao/exclusoes')
def deletion_log(request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op:return RedirectResponse('/login',303)
    from .config import TZ
    from datetime import timezone
    rows=[(r,json.loads(r.snapshot),r.deleted_at.replace(tzinfo=timezone.utc).astimezone(TZ)) for r in db.scalars(
        select(OrderDeletionLog).where(OrderDeletionLog.company_id==op.company_id).order_by(OrderDeletionLog.id.desc())).all()]
    return render(request,op,'consignment_deletions.html',rows=rows)

# Cancelamento administrativo de testes: somente fechamentos inteiros, sem pagamentos.
def test_cleanup_plan(db, op, sid, lock=False):
    from .models import ReceiptItem
    s = settlement_for(db, op, sid)
    if lock:
        network_for(db, op, s.network_id, lock=True); db.refresh(s)
    if s.status != 'FECHADO':
        raise HTTPException(409, 'Somente fechamento confirmado pode ser cancelado por esta rotina.')
    report = json.loads(s.snapshot)
    links = db.scalars(select(ConsignmentDelivery).where(ConsignmentDelivery.settlement_id == sid)).all()
    ids = {l.order_id for l in links}
    if not ids or ids != {x[0] for x in report['source']} or any(l.company_id != op.company_id or l.network_id != s.network_id for l in links):
        raise HTTPException(409, 'Vínculos divergentes; cancelamento bloqueado.')
    deliveries = [db.get(Order, i) for i in sorted(ids)]
    if any(not o or o.company_id != op.company_id or o.status != 'CONSIGNMENT_CLOSED' or o.receivable for o in deliveries):
        raise HTTPException(409, 'Entregas inconsistentes; cancelamento bloqueado.')
    sales=[]; recs=[]
    for b in report['branches']:
        if not b.get('billing_order_id'):
            if any(p['sold'] for p in b['products']): raise HTTPException(409, 'Documento financeiro ausente.')
            continue
        o=db.get(Order,b['billing_order_id'])
        if not o or o.company_id != op.company_id or o.client_id != b['id'] or o.status != 'CONSIGNMENT_SALE' or o.number != f'FEC-{sid:05d}-{o.client_id:05d}':
            raise HTTPException(409,'Documento financeiro divergente.')
        sales.append(o)
        q=select(Receivable).where(Receivable.order_id==o.id)
        if lock:q=q.with_for_update()
        r=db.scalar(q)
        if r:
            if r.id != b.get('receivable_id') or r.company_id != op.company_id or r.client_id != o.client_id or r.amount_paid != 0 or r.paid_at or r.status=='PAGO' or db.scalar(select(ReceiptItem.id).where(ReceiptItem.receivable_id==r.id)):
                raise HTTPException(409,'Existe pagamento, recibo ou divergência. Nenhum dado foi excluído.')
            recs.append(r)
        elif b.get('receivable_id'): raise HTTPException(409,'Título financeiro ausente.')
    state=dict(deliveries=[dict(id=o.id,number=o.number,branch=o.client.trade_name or o.client.company_name,day=str(o.delivery_date),total=str(o.total)) for o in deliveries],sales=[dict(id=o.id,number=o.number,total=str(o.total)) for o in sales],receivables=[dict(id=r.id,order=r.order.number,branch=r.client.trade_name or r.client.company_name,due=str(r.due_date),amount=str(r.amount)) for r in recs])
    return s,report,deliveries,sales,recs,state


@router.get('/admin/consignacao/fechamentos/{sid}/limpar-teste')
def cleanup_get(sid:int,request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op or op.role!='ADMIN': raise HTTPException(403)
    s,report,_,_,_,state=test_cleanup_plan(db,op,sid)
    return render(request,op,'consignment_cleanup.html',closing=s,report=report,state=state,token=token(op,'cleanup',settlement=sid,fingerprint=digest(state)))


@router.post('/admin/consignacao/fechamentos/{sid}/limpar-teste')
async def cleanup_post(sid:int,request:Request,db:Session=Depends(get_db)):
    op=require_operator(request,db)
    if not op or op.role!='ADMIN': raise HTTPException(403)
    form=await request.form(); data=signed(form.get('token',''),op,'cleanup')
    if data.get('settlement')!=sid or form.get('confirmation')!='EXCLUIR TESTE' or form.get('backup')!='yes': raise HTTPException(400,'Confirme o backup e a exclusão de teste.')
    s,report,deliveries,sales,recs,state=test_cleanup_plan(db,op,sid,True)
    if digest(state)!=data['fingerprint']: raise HTTPException(409,'Dados mudaram. Confira novamente.')
    for o in deliveries+sales:
        snap=dict(number=o.number,branch=o.client.trade_name or o.client.company_name,day=str(o.delivery_date),total=str(o.total),reason='Cancelamento de teste',settlement=sid,financial=state,items=[dict(name=i.product.name,quantity=str(i.quantity),price=str(i.unit_price),total=str(i.total)) for i in o.items])
        db.add(OrderDeletionLog(company_id=op.company_id,order_id=o.id,operator_id=op.id,operator_name=op.name,snapshot=packed(snap)))
        o.status='CONSIGNMENT_DELETED'; o.print_revision+=1
    for r in recs: db.delete(r)
    s.status='CANCELADO_TESTE'; report['cleanup']=dict(operator=op.name,at=datetime.utcnow().isoformat(),records=state); s.snapshot=packed(report)
    db.commit()
    flash(request,'Teste cancelado: entregas retiradas dos totais e títulos excluídos. Histórico preservado.')
    return RedirectResponse(f'/admin/consignacao/fechamentos/{sid}',303)


@router.get('/admin/relatorios/perdas', include_in_schema=False)
@router.get('/admin/consignacao/perdas')
def loss_report(request: Request, start: date | None = None, end: date | None = None,
                client_id: int = 0, network_id: int = 0, db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    end = end or today_local()
    start = start or end - timedelta(days=min(29, (end - date.min).days))
    if start > end:
        raise HTTPException(400, 'Período inválido: a data inicial deve ser anterior ou igual à final.')
    if network_id:
        network_for(db, op, network_id)
    clients = db.scalars(select(Client).where(Client.company_id == op.company_id).order_by(Client.company_name)).all()
    if client_id and not any(c.id == client_id for c in clients):
        raise HTTPException(404, 'Cliente não encontrado.')
    groups = losses_by_client(db, op.company_id, start, end, client_id, network_id)
    return render(request, op, 'report_losses.html', groups=groups, clients=clients,
                  networks=network_choices(db, op.company_id), client_id=client_id, network_id=network_id,
                  start=start, end=end, total_loss=sum((g['value'] for g in groups), D(0)))


@router.get('/admin/consignacao/dashboard')
def dashboard(request: Request, start: date | None = None, end: date | None = None,
              client_id: int = 0, network_id: int = 0, grouping: str = 'auto', db: Session = Depends(get_db)):
    op = require_operator(request, db)
    if not op:
        return RedirectResponse('/login', 303)
    end = end or today_local()
    start = start or end - timedelta(days=min(29, (end - date.min).days))
    if start > end:
        raise HTTPException(400, 'Período inválido: a data inicial deve ser anterior ou igual à final.')
    if grouping not in ('auto','day','week','month'):
        raise HTTPException(400, 'Agrupamento inválido.')
    if network_id:
        network_for(db, op, network_id)
    clients = db.scalars(select(Client).where(Client.company_id == op.company_id).order_by(Client.company_name)).all()
    if client_id and not any(c.id == client_id for c in clients):
        raise HTTPException(404, 'Cliente não encontrado.')
    data = consignment_dashboard(db, op.company_id, start, end, client_id, network_id, grouping)
    return render(request, op, 'consignment_dashboard.html', data=data, chart=dashboard_chart(data['series']),
                  clients=clients, networks=network_choices(db, op.company_id), client_id=client_id,
                  network_id=network_id, start=start, end=end, grouping=grouping)
