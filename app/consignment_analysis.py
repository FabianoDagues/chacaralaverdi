"""Consultas somente leitura sobre os fechamentos confirmados de consignação."""
from datetime import date
from decimal import Decimal
import json
from sqlalchemy import select
from .models import ConsignmentSettlement

# Dia da semana da ENTREGA, não o dia em que o operador abre a tela.
INCREASE = (20, 50, 50, 20, 20, 100, 0)
DAYS = ('Segunda-feira', 'Terça-feira', 'Quarta-feira', 'Quinta-feira',
        'Sexta-feira', 'Sábado', 'Domingo')
D = Decimal


def confirmed(db, company_id, start=None, end=None, network_id=0):
    q = select(ConsignmentSettlement).where(
        ConsignmentSettlement.company_id == company_id,
        ConsignmentSettlement.status == 'FECHADO')
    if start is not None:
        q = q.where(ConsignmentSettlement.cutoff >= start)
    if end is not None:
        q = q.where(ConsignmentSettlement.cutoff <= end)
    if network_id:
        q = q.where(ConsignmentSettlement.network_id == network_id)
    return db.scalars(q.order_by(ConsignmentSettlement.cutoff.desc(),
                                 ConsignmentSettlement.closed_at.desc(),
                                 ConsignmentSettlement.id.desc()))


def delivery_suggestions(db, company_id, client_id, target, product_ids, today):
    """Último período confirmado que contém cada produto da filial.

    Denominador: dias corridos entre primeira entrega daquela filial e corte,
    inclusive. Não há vendas diárias no banco, apenas vendas do fechamento.
    Não usa períodos futuros nem o próprio dia da entrega.
    """
    from datetime import timedelta
    missing = set(product_ids)
    suggestions = {}
    if not missing or target == date.min:
        return suggestions
    limit = min(target - timedelta(days=1), today)
    multiplier = 100 + INCREASE[target.weekday()]
    for closing in confirmed(db, company_id, end=limit):
        report = json.loads(closing.snapshot)
        for branch in report['branches']:
            if branch['id'] != client_id:
                continue
            products = branch['products']
            if not any(p['id'] in missing for p in products):
                continue
            first = min(date.fromisoformat(lot['day']) for p in products for lot in p['lots'])
            days = (closing.cutoff - first).days + 1
            if days <= 0:
                continue
            for p in products:
                pid = p['id']
                if pid not in missing:
                    continue
                sold = int(p['sold'])
                average = D(sold) / days
                # Integer ceiling avoids rounding a near-integer Decimal ratio up by mistake.
                qty = (sold * multiplier + days * 100 - 1) // (days * 100)
                suggestions[pid] = dict(quantity=qty, sold=sold, days=days, average=average,
                    first=first, cutoff=closing.cutoff, closing_id=closing.id,
                    increase=INCREASE[target.weekday()])
                missing.remove(pid)
        if not missing:
            break
    return suggestions


def loss_rate(delivered, loss):
    return D(loss) * 100 / delivered if delivered else D(0)


def losses_by_client(db, company_id, start, end, client_id=0, network_id=0):
    """Um fechamento inteiro pertence ao período de seu corte; não rateia vendas por dia."""
    groups = {}
    for closing in confirmed(db, company_id, start, end, network_id):
        report = json.loads(closing.snapshot)
        for b in report['branches']:
            if client_id and b['id'] != client_id:
                continue
            group = groups.setdefault(b['id'], dict(name=b['name'], document=b.get('document',''),
                matrices=set(), products={}, units={}, value=D(0), closings=set()))
            group['matrices'].add(report['matrix'])
            group['closings'].add(closing.id)
            for p in b['products']:
                # Histórico de unidade é respeitado, mesmo se cadastro atual mudou.
                key = (p['id'], p['unit'])
                row = group['products'].setdefault(key, dict(name=p['name'], unit=p['unit'],
                    delivered=0, sold=0, loss=0, value=D(0)))
                unit = group['units'].setdefault(p['unit'], dict(delivered=0, sold=0, loss=0))
                for field in ('delivered','sold','loss'):
                    row[field] += int(p[field])
                    unit[field] += int(p[field])
                value = sum((D(lot['loss']) * D(lot['price']) for lot in p['lots']), D(0))
                row['value'] += value
                group['value'] += value
    for group in groups.values():
        for row in list(group['products'].values()) + list(group['units'].values()):
            row['rate'] = loss_rate(row['delivered'], row['loss'])
        group['products'] = sorted(group['products'].values(), key=lambda p: (p['name'].casefold(), p['unit']))
        group['matrices'] = sorted(group['matrices'])
    return sorted(groups.values(), key=lambda g: g['name'].casefold())


def consignment_dashboard(db, company_id, start, end, client_id=0, network_id=0, grouping='auto'):
    """Aggregate immutable confirmed snapshots, never current product prices or payments.

    Period is cutoff, not delivery day or payment day. Quantity ranks are per unit;
    cross-client/network comparisons use money to avoid mixing kg and units.
    """
    from datetime import timedelta
    def metrics():
        return dict(sales=D(0), loss_value=D(0), units={}, closings=set(), clients=set())

    def add(m, p, sales, loss, sid, cid):
        m['sales'] += sales
        m['loss_value'] += loss
        m['closings'].add(sid)
        m['clients'].add(cid)
        u = m['units'].setdefault(p['unit'], dict(delivered=0, sold=0, loss=0))
        for field in ('delivered','sold','loss'):
            u[field] += int(p[field])

    def finish(m):
        m['potential'] = m['sales'] + m['loss_value']
        m['rate'] = loss_rate(m['potential'], m['loss_value'])
        for u in m['units'].values():
            u['rate'] = loss_rate(u['delivered'], u['loss'])
        return m

    days = (end-start).days+1
    if grouping == 'auto':
        grouping = 'day' if days <= 45 else 'week' if days <= 180 else 'month'
    def bucket(day):
        if grouping == 'week':
            return day - timedelta(days=day.weekday())
        if grouping == 'month':
            return day.replace(day=1)
        return day

    total, matrices, clients, timeline = metrics(), {}, {}, {}
    for closing in confirmed(db, company_id, start, end, network_id):
        report = json.loads(closing.snapshot)
        for b in report['branches']:
            cid = b['id']
            if client_id and cid != client_id:
                continue
            c = clients.setdefault(cid, dict(metrics(), id=cid, name=b['name'], matrices=set(), products={}))
            c['matrices'].add(report['matrix'])
            m = matrices.setdefault(closing.network_id, dict(metrics(), id=closing.network_id, name=report['matrix']))
            t = timeline.setdefault(bucket(closing.cutoff), metrics())
            for p in b['products']:
                sales = D(p['total'])
                loss = sum((D(lot['loss']) * D(lot['price']) for lot in p['lots']), D(0))
                pr = c['products'].setdefault((p['id'],p['unit']), dict(id=p['id'],name=p['name'],unit=p['unit'],delivered=0,sold=0,loss=0,sales=D(0),loss_value=D(0)))
                for field in ('delivered','sold','loss'):
                    pr[field] += int(p[field])
                pr['sales'] += sales
                pr['loss_value'] += loss
                for row in (total,m,c,t):
                    add(row,p,sales,loss,closing.id,cid)
    finish(total)
    for c in clients.values():
        finish(c)
        c['matrices'] = sorted(c['matrices'])
        by_unit = {}
        for p in c['products'].values():
            p['rate'] = loss_rate(p['delivered'],p['loss'])
            by_unit.setdefault(p['unit'], []).append(p)
        c['rankings'] = []
        for unit, rows in sorted(by_unit.items()):
            c['rankings'].append(dict(unit=unit,
                sold=sorted((p for p in rows if p['sold']>0),key=lambda p:(-p['sold'],p['name'].casefold(),p['id'])),
                losses=sorted((p for p in rows if p['loss']>0),key=lambda p:(-p['loss'],p['name'].casefold(),p['id']))))
        c['top_loss_value'] = max(c['products'].values(),key=lambda p:(p['loss_value'],p['loss']),default=None)
        if c['top_loss_value'] and not c['top_loss_value']['loss_value']:
            c['top_loss_value'] = None
    client_rows = sorted(clients.values(),key=lambda c:(-c['loss_value'],c['name'].casefold(),c['id']))
    matrix_rows = sorted((finish(m) for m in matrices.values()),key=lambda m:(-m['sales'],m['name'].casefold(),m['id']))

    # Show zero periods explicitly when practical. For very long ranges only show
    # buckets with recorded closings; the table and totals always include all data.
    dates = []
    cursor = bucket(start)
    while cursor <= end and len(dates) <= 366:
        dates.append(cursor)
        if grouping == 'month':
            if cursor.year == 9999 and cursor.month == 12: break
            cursor = cursor.replace(year=cursor.year+(cursor.month==12),month=cursor.month%12+1)
        else:
            step = 7 if grouping=='week' else 1
            if (date.max-cursor).days < step: break
            cursor += timedelta(days=step)
    sparse = len(dates)>366
    if sparse:
        dates = sorted(timeline)
    series = []
    if total['closings']:
        for day in dates:
            t = timeline.get(day) or metrics()
            if grouping == 'month':
                label = day.strftime('%m/%Y')
            elif grouping == 'week':
                last = day + timedelta(days=min(6,(date.max-day).days))
                label = max(day,start).strftime('%d/%m/%y')+'–'+min(last,end).strftime('%d/%m/%y')
            else:
                label = day.strftime('%d/%m/%y')
            series.append(dict(day=day,label=label,sales=t['sales'],loss_value=t['loss_value'],count=len(t['closings'])))
    return dict(total=total, matrices=matrix_rows, clients=client_rows, series=series,
                grouping=grouping,sparse=sparse)


def dashboard_chart(series):
    """SVG geometry only: no remote chart dependencies or script injection."""
    if not series:
        return None
    # Keep all plotted buckets and limit only the number of axis labels.
    peak=max((max(r['sales'],r['loss_value']) for r in series),default=D(0)) or D(1)
    left,right,top,bottom=98,866,20,224
    n=len(series)
    positions=[]
    for i,r in enumerate(series):
        x= (left+right)/2 if n==1 else left+(right-left)*i/(n-1)
        ys=bottom-float(r['sales']/peak)*(bottom-top)
        yl=bottom-float(r['loss_value']/peak)*(bottom-top)
        positions.append(dict(x=round(x,2),ys=round(ys,2),yl=round(yl,2),label=r['label'],sales=r['sales'],loss_value=r['loss_value']))
    ticks=sorted({round(i*(n-1)/min(4,max(1,n-1))) for i in range(min(4,max(1,n-1))+1)})
    return dict(sales=' '.join(f"{p['x']},{p['ys']}" for p in positions),losses=' '.join(f"{p['x']},{p['yl']}" for p in positions),
                points=positions, labels=[positions[i] for i in ticks], y_ticks=[dict(y=bottom-(bottom-top)*i/4,value=peak*i/4) for i in range(5)])
