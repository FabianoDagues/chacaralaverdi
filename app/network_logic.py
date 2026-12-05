from sqlalchemy import select
from fastapi import HTTPException
from .models import RetailNetwork, ClientNetwork


def network_choices(db, company_id):
    return db.scalars(select(RetailNetwork).where(RetailNetwork.company_id==company_id).order_by(RetailNetwork.name)).all()


def client_network_id(db, client_id):
    link=db.get(ClientNetwork,client_id) if client_id else None
    return link.network_id if link else 0


def validate_network(db, company_id, raw):
    try:
        value=int(raw or 0)
    except (TypeError,ValueError):
        raise HTTPException(400,'Matriz inválida.')
    if value:
        network=db.get(RetailNetwork,value)
        if not network or network.company_id!=company_id:
            raise HTTPException(400,'Matriz inválida para esta empresa.')
    return value


def assign_network(db, client, network_id):
    link=db.get(ClientNetwork,client.id)
    if not network_id:
        if link:db.delete(link)
    elif link:link.network_id=network_id
    else:db.add(ClientNetwork(client_id=client.id,network_id=network_id,company_id=client.company_id))
