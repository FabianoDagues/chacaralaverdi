"""Execute com dependências do app + httpx; usa apenas banco temporário."""
import os,tempfile,pathlib,sys,re,html
from datetime import timedelta
from decimal import Decimal
tmp=tempfile.TemporaryDirectory()
os.environ['DATABASE_URL']='sqlite:///'+str(pathlib.Path(tmp.name)/'test.db')
os.environ['ADMIN_EMAIL']='test@example.invalid';os.environ['ADMIN_PASSWORD']='test-only-pass-411'
os.environ['COOKIE_SECURE']='0'
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from app.main import app
from app.db import SessionLocal
from app.models import *
from app.security import hash_password
from app.utils import today_local
import unittest


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web=TestClient(app);cls.web.__enter__()
        cls.web.post('/login',data={'email':os.environ['ADMIN_EMAIL'],'password':os.environ['ADMIN_PASSWORD']})
        with SessionLocal() as db:
            co=db.get(Company,1);co.delivery_select=True;co.cutoff_enabled=False
            other=Company(legal_name='Other',trade_name='Other');db.add(other);db.flush()
            n=RetailNetwork(company_id=1,name='Rede X');foreign=RetailNetwork(company_id=other.id,name='Other');db.add_all([n,foreign]);db.flush()
            cls.nid=n.id;cls.foreign=foreign.id
            cls.clients=[]
            for i in range(2):
                c=Client(company_id=1,company_name=f'Filial {i}',email=f'client{i}@example.invalid',password_hash=hash_password('clientpass'),is_active=True,payment_terms_days=7)
                db.add(c);db.flush();cls.clients.append(c.id);db.add(ClientNetwork(client_id=c.id,network_id=n.id,company_id=1))
            p=Product(company_id=1,code='ALF',name='Alface',unit='un',default_price=Decimal('3.50'),is_active=True);db.add(p);db.flush();cls.pid=p.id
            for offset in range(10):
                db.add(Availability(company_id=1,sale_date=today_local()+timedelta(days=offset),product_id=p.id,stock_limit=10))
            db.commit()
    @classmethod
    def tearDownClass(cls):cls.web.__exit__(None,None,None);tmp.cleanup()
    def form(self,offset=0):
        day=today_local()+timedelta(days=offset)
        r=self.web.get(f'/admin/pedidos-rede?network_id={self.nid}&target={day}')
        self.assertEqual(r.status_code,200)
        token=html.unescape(re.search('name="token" value="([^"]+)"',r.text).group(1))
        return dict(token=token,branch_id=[str(i) for i in self.clients],**{f'q_{self.clients[0]}_{self.pid}':'2',f'q_{self.clients[1]}_{self.pid}':'3'})
    def test_01_create_and_replay(self):
        form=self.form()
        r=self.web.post('/admin/pedidos-rede',data=form);self.assertEqual(r.status_code,200);self.assertIn('Pedidos gerados',r.text)
        self.web.post('/admin/pedidos-rede',data=form)
        with SessionLocal() as db:
            orders=db.scalars(select(Order).where(Order.delivery_date==today_local())).all()
            self.assertEqual(len(orders),2);self.assertEqual(sum(o.total for o in orders),Decimal('17.50'))
            self.assertEqual(db.scalar(select(func.count(Receivable.id))),2)
            self.assertEqual(db.scalar(select(func.sum(OrderItem.quantity))),5)
        self.assertIn('Alface',self.web.get(f'/admin/relatorios/colheita?target={today_local()}').text)
        self.assertIn('Alface',self.web.get(f'/admin?summary_date={today_local()}').text)
        self.assertIn('17,50',self.web.get(f'/admin/relatorios/redes?network_id={self.nid}').text)
        self.assertEqual(self.web.post('/admin/pedidos-rede',data=self.form()).status_code,400)
    def test_02_aggregate_stock_atomic(self):
        form=self.form(1)
        for cid in self.clients:form[f'q_{cid}_{self.pid}']='6'
        r=self.web.post('/admin/pedidos-rede',data=form);self.assertEqual(r.status_code,400)
        with SessionLocal() as db:self.assertIsNone(db.scalar(select(Order.id).where(Order.delivery_date==today_local()+timedelta(days=1))))
    def test_03_tenant_and_auth(self):
        self.assertEqual(self.web.get(f'/admin/pedidos-rede?network_id={self.foreign}').status_code,404)
        self.assertEqual(self.web.get(f'/admin/relatorios/redes?network_id={self.foreign}').status_code,404)
        self.assertEqual(TestClient(app).get('/admin/redes',follow_redirects=False).status_code,303)
        form=self.form(2);form['token']+='bad'
        self.assertEqual(self.web.post('/admin/pedidos-rede',data=form).status_code,400)
    def test_04_portal_and_reports_unchanged(self):
        client=TestClient(app)
        client.post('/cliente/login',data={'email':'client0@example.invalid','password':'clientpass'})
        page=client.get('/cliente/pedido')
        self.assertIn('data-qty-action="plus"',page.text)
        r=client.post('/cliente/pedido',data={'delivery':str(today_local()+timedelta(days=3)),'selected':'1',f'qty_{self.pid}':'1'})
        self.assertEqual(r.status_code,200)
        self.assertIn('PEDIDO ENVIADO',r.text)
    def test_05_client_edit_membership_only(self):
        cid=self.clients[0]
        self.assertEqual(self.web.get(f'/admin/clientes/{cid}/editar').status_code,200)
        # Existing memberships do not change client's credential or historical orders.
        with SessionLocal() as db:
            c=db.get(Client,cid);old=c.password_hash
        self.web.post(f'/admin/clientes/{cid}/editar',data={'company_name':'Filial 0','email':'client0@example.invalid','payment_terms_days':'7','is_active':'on','network_id':str(self.nid)})
        with SessionLocal() as db:self.assertEqual(db.get(Client,cid).password_hash,old)
    def test_06_credit_and_noninteger(self):
        form=self.form(4);form[f'q_{self.clients[0]}_{self.pid}']='1.5'
        self.assertEqual(self.web.post('/admin/pedidos-rede',data=form).status_code,400)
        with SessionLocal() as db:
            db.get(Client,self.clients[0]).credit_limit=Decimal('.01');db.commit()
        self.assertEqual(self.web.post('/admin/pedidos-rede',data=self.form(4)).status_code,400)
        with SessionLocal() as db:
            db.get(Client,self.clients[0]).credit_limit=None;db.commit()


if __name__=='__main__':unittest.main(verbosity=2)
