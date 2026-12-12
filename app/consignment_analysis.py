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
