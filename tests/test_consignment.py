"""Banco temporário, sem acessar produção. Execute isoladamente: python tests/test_consignment.py."""
import os, tempfile, pathlib, sys, re, html, json
from datetime import timedelta, datetime
from decimal import Decimal
import unittest
from unittest.mock import patch
folder=tempfile.TemporaryDirectory()
os.environ['DATABASE_URL']='sqlite:///'+str(pathlib.Path(folder.name)/'test.db')
os.environ['COOKIE_SECURE']='0'
os.environ['ADMIN_EMAIL']='test@example.invalid';os.environ['ADMIN_PASSWORD']='temporary-test-pass'
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from sqlalchemy import select,func,event
from app.main import app, startup, reserved_by_product
from app.db import SessionLocal,engine
from app.models import *
from app.security import hash_password
from app.utils import today_local

@event.listens_for(engine,'connect')
def fk(dbapi,record):dbapi.execute('PRAGMA foreign_keys=ON')

class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web=TestClient(app);cls.web.__enter__()
        cls.web.post('/login',data={'email':os.environ['ADMIN_EMAIL'],'password':os.environ['ADMIN_PASSWORD']})
        with SessionLocal() as db:
            db.get(Company,1).delivery_select=True;db.get(Company,1).cutoff_enabled=False
            n=RetailNetwork(company_id=1,name='Matriz A');db.add(n);db.flush();cls.nid=n.id
            cls.cids=[]
            for i in range(5):
                c=Client(company_id=1,company_name=f'Loja {i}',email=f'loja{i}@example.invalid',password_hash=hash_password('test-client'),payment_terms_days=7)
                db.add(c);db.flush();cls.cids.append(c.id);db.add(ClientNetwork(company_id=1,network_id=n.id,client_id=c.id))
            p=Product(company_id=1,code='ALF',name='Alface',unit='UN',default_price=2);db.add(p);db.flush();cls.pid=p.id
            for off in range(6):db.add(Availability(company_id=1,product_id=p.id,sale_date=today_local()+timedelta(days=off),stock_limit=200))
            old=Order(company_id=1,client_id=cls.cids[4],number='OLD-KEEP',delivery_date=today_local()-timedelta(days=20),status='SUBMITTED',total=7)
            db.add(old);db.flush();old.items.append(OrderItem(product_id=p.id,quantity=1,unit_price=7,total=7))
            db.add(Receivable(company_id=1,client_id=cls.cids[4],order_id=old.id,due_date=today_local(),amount=7,amount_paid=7,status='PAGO'))
            cls.oldid=old.id
            other=Company(legal_name='Other',trade_name='Other');db.add(other);db.flush()
            foreign=RetailNetwork(company_id=other.id,name='Foreign');db.add(foreign);db.flush();cls.foreign=foreign.id
            db.commit()
        cls.original=cls.legacy()
    @classmethod
    def tearDownClass(cls):cls.web.__exit__(None,None,None);folder.cleanup()
    @classmethod
    def legacy(cls):
        with SessionLocal() as db:
            o=db.get(Order,cls.oldid);r=o.receivable
            return (o.number,o.status,str(o.total),[(i.product_id,str(i.quantity),str(i.total)) for i in o.items],str(r.amount),str(r.amount_paid),r.status)
    def token(self,r):
        self.assertEqual(r.status_code,200,r.text[:400]);return html.unescape(re.search(r'name="token" value="([^"]+)"',r.text).group(1))
    def form(self,idx=0,off=0,q=50):
        r=self.web.get(f'/admin/consignacao/entregas?network_id={self.nid}&branch_id={self.cids[idx]}&target={today_local()+timedelta(days=off)}')
        self.assertIn('data-qty-action="plus"',r.text)
        return dict(token=self.token(r),**{f'qty_{self.pid}':str(q)})
    def count(self,values):
        r=self.web.get(f'/admin/consignacao/apuracao?network_id={self.nid}')
        return self.web.post('/admin/consignacao/apuracao',data=dict(token=self.token(r),**{f'sold_{self.cids[i]}_{self.pid}':str(v) for i,v in values.items()}))
    def test_01_deliver_and_close_fifo(self):
        form=self.form();r=self.web.post('/admin/consignacao/entregas',data=form);self.assertEqual(r.status_code,200,r.text)
        self.web.post('/admin/consignacao/entregas',data=form)
        with SessionLocal() as db:
            orders=db.scalars(select(Order).where(Order.status=='CONSIGNMENT_PENDING')).all();self.assertEqual(len(orders),1)
            orders[0].delivery_date=today_local()-timedelta(days=1)
            db.scalar(select(Availability).where(Availability.sale_date==today_local())).price_override=3
            db.commit();self.assertEqual(db.scalar(select(func.count(Receivable.id))),1)
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data=self.form()).status_code,200)
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data=self.form(1,q=10)).status_code,200)
        # Overselling and inactive/foreign values do not create partial orders.
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data=self.form(2,q=141)).status_code,400)
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data=self.form(2,q='1.5')).status_code,400)
        self.assertEqual(self.count({0:101,1:10}).status_code,400)
        preview=self.count({0:60,1:10});self.assertEqual(preview.status_code,200,preview.text)
        self.assertIn('130,00',preview.text);self.assertIn('160,00',preview.text)
        with SessionLocal() as db:
            self.assertEqual(db.scalar(select(func.count(Receivable.id))),1)
            closing=db.scalar(select(ConsignmentSettlement));sid=closing.id
            snap=json.loads(closing.snapshot);self.assertEqual(snap['branches'][0]['products'][0]['loss'],40)
            # Change live prices: closing must preserve original delivery prices.
            db.get(Product,self.pid).default_price=99;db.commit()
        form={'token':self.token(preview)}
        for _ in range(2):
            done=self.web.post(f'/admin/consignacao/fechamentos/{sid}/confirmar',data=form);self.assertEqual(done.status_code,200,done.text)
        with SessionLocal() as db:
            self.assertEqual(db.scalar(select(func.count(Receivable.id))),3)
            self.assertEqual(db.scalar(select(func.sum(Receivable.amount)).where(Receivable.order_id!=self.oldid)),Decimal(160))
            self.assertEqual(db.scalar(select(func.count(Order.id)).where(Order.status=='CONSIGNMENT_CLOSED')),3)
            self.assertEqual(reserved_by_product(db,1,today_local())[self.pid],60)
        self.assertIn('Nenhuma entrega consignada pendente',self.web.get(f'/admin/consignacao/apuracao?network_id={self.nid}').text)
        self.assertIn('Alface',self.web.get(f'/admin/relatorios/colheita?target={today_local()}').text)
        self.assertIn('Alface',self.web.get(f'/admin?summary_date={today_local()}').text)
        sales=self.web.get(f'/admin/relatorios/vendas?start={today_local()}&end={today_local()}')
        self.assertIn('160,00',sales.text)
        self.assertEqual(self.legacy(),self.original)
        for path in ['/admin/consignacao/fechamentos','/admin/receber',f'/admin/relatorios/redes?network_id={self.nid}']:
            self.assertEqual(self.web.get(path).status_code,200,path)
    def test_02_stale_preview_zero_and_discard(self):
        self.web.post('/admin/consignacao/entregas',data=self.form(2,q=10))
        preview=self.count({2:0});url=preview.url.path
        self.web.post('/admin/consignacao/entregas',data=self.form(3,q=10))
        self.assertEqual(self.web.post(url+'/confirmar',data={'token':self.token(preview)}).status_code,409)
        self.assertEqual(self.web.post(url+'/descartar',data={'token':self.token(preview)}).status_code,200)
        preview=self.count({2:0,3:0});url=preview.url.path
        self.assertEqual(self.web.post(url+'/confirmar',data={'token':self.token(preview)}).status_code,200)
        with SessionLocal() as db:
            self.assertEqual(db.scalar(select(func.count(Receivable.id))),3)
            self.assertEqual(db.scalar(select(func.count(Order.id)).where(Order.status=='CONSIGNMENT_SALE')),2)
        self.assertEqual(self.legacy(),self.original)
    def test_03_auth_legacy_routes_and_client(self):
        self.assertEqual(TestClient(app).get('/admin/consignacao/entregas',follow_redirects=False).status_code,303)
        self.assertEqual(self.web.get(f'/admin/consignacao/entregas?network_id={self.foreign}').status_code,404)
        self.assertEqual(self.web.get('/admin/pedidos-rede').status_code,404)
        self.assertEqual(self.web.get('/admin/importar-texto').status_code,404)
        client=TestClient(app);client.post('/cliente/login',data={'email':'loja4@example.invalid','password':'test-client'})
        self.assertIn('data-qty-action="plus"',client.get('/cliente/pedido').text)
        response=client.post('/cliente/pedido',data={'delivery':str(today_local()+timedelta(days=3)),'selected':'1',f'qty_{self.pid}':'1'})
        self.assertEqual(response.status_code,200,response.text);self.assertIn('PEDIDO ENVIADO',response.text)
        with SessionLocal() as db:
            o=db.scalar(select(Order).where(Order.client_id==self.cids[4],Order.delivery_date==today_local()+timedelta(days=3)))
            self.assertIsNotNone(o.receivable)
            con=db.scalar(select(Order).where(Order.client_id==self.cids[0],Order.status=='CONSIGNMENT_CLOSED'));conid=con.id
        branch=TestClient(app);branch.post('/cliente/login',data={'email':'loja0@example.invalid','password':'test-client'})
        branch.post(f'/cliente/pedidos/{conid}/excluir')
        with SessionLocal() as db:self.assertIsNotNone(db.get(Order,conid))
    def test_04_receive_closing_and_receipt(self):
        with SessionLocal() as db:
            rec=db.scalar(select(Receivable).where(Receivable.order_id!=self.oldid).order_by(Receivable.id))
            rid=rec.id;amount=rec.amount
        result=self.web.post(f'/admin/receber/{rid}/pagamento',data={'payment_amount':str(amount),'payment_method':'PIX','notes':'Teste'})
        self.assertEqual(result.status_code,200,result.text)
        with SessionLocal() as db:
            self.assertEqual(db.get(Receivable,rid).status,'PAGO')
            self.assertEqual(db.scalar(select(Receipt).order_by(Receipt.id.desc())).total,amount)
        self.assertEqual(self.legacy(),self.original)

    def test_05_backup_footer_and_startup_preserves(self):
        self.assertIn('Sem confirmação registrada',self.web.get('/admin').text)
        with SessionLocal() as db:
            db.add(BackupRun(completed_at=datetime.utcnow(),object_key='test',sha256='a'*64,size_bytes=100));db.commit()
        page=self.web.get('/admin').text
        self.assertIn('v4.18',page);self.assertIn('(Brasília)',page)
        with patch('app.main.startup_reminder_worker'):
            startup();startup()
        self.assertEqual(self.legacy(),self.original)

    def test_06_edit_delete_audit_and_future(self):
        day=today_local()+timedelta(days=2)
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data=self.form(0,2,100)).status_code,200)
        self.web.post('/admin/consignacao/entregas',data=self.form(1,2,90))
        url=f'/admin/consignacao/entregas?network_id={self.nid}&branch_id={self.cids[0]}&target={day}'
        page=self.web.get(url)
        self.assertIn('Editando CON-',page.text)
        self.assertIn(f'name="qty_{self.pid}" value="100"',page.text)
        edit_token=self.token(page)
        with SessionLocal() as db:
            order=db.scalar(select(Order).where(Order.client_id==self.cids[0],Order.delivery_date==day));oid=order.id
            price=order.items[0].unit_price
            db.scalar(select(Availability).where(Availability.sale_date==day)).price_override=1;db.commit()
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data={'token':edit_token,f'qty_{self.pid}':'111'}).status_code,400)
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data={'token':edit_token,f'qty_{self.pid}':'110'}).status_code,200)
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data={'token':edit_token,f'qty_{self.pid}':'100'}).status_code,409)
        with SessionLocal() as db:
            order=db.get(Order,oid);self.assertEqual(order.items[0].quantity,110);self.assertEqual(order.items[0].unit_price,price)
            self.assertEqual(reserved_by_product(db,1,day)[self.pid],200)
            self.assertIsNone(order.receivable)
        # Future dates are valid for both rendering and saving a preview.
        ap=self.web.get(f'/admin/consignacao/apuracao?network_id={self.nid}&cutoff={day}')
        self.assertEqual(ap.status_code,200);self.assertIn('Data futura selecionada',ap.text)
        preview=self.web.post('/admin/consignacao/apuracao',data={'token':self.token(ap),f'sold_{self.cids[0]}_{self.pid}':'60',f'sold_{self.cids[1]}_{self.pid}':'50'})
        self.assertEqual(preview.status_code,200)
        page=self.web.get(url)
        tokens=re.findall(r'name="token" value="([^"]+)"',page.text)
        delete_token=html.unescape(tokens[-1])
        endpoint=f'/admin/consignacao/entregas/{oid}/excluir'
        self.assertIn('Tem certeza que deseja excluir',page.text)
        self.assertEqual(self.web.post(endpoint,data={'token':delete_token}).status_code,400)
        for _ in range(2):self.assertEqual(self.web.post(endpoint,data={'token':delete_token,'confirmation':'yes'}).status_code,200)
        with SessionLocal() as db:
            self.assertEqual(db.get(Order,oid).status,'CONSIGNMENT_DELETED')
            logs=db.scalars(select(OrderDeletionLog).where(OrderDeletionLog.order_id==oid)).all();self.assertEqual(len(logs),1)
            self.assertTrue(logs[0].operator_name);self.assertEqual(json.loads(logs[0].snapshot)['items'][0]['quantity'],'110.000')
            self.assertEqual(reserved_by_product(db,1,day)[self.pid],90)
        # Deletion invalidates the saved preview; it cannot bill a removed delivery.
        self.assertEqual(self.web.post(preview.url.path+'/confirmar',data={'token':self.token(preview)}).status_code,409)
        self.assertEqual(self.web.get('/admin/consignacao/exclusoes').status_code,200)
        self.assertEqual(self.legacy(),self.original)
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data=self.form(0,2,10)).status_code,200)
        self.web.post(preview.url.path+'/descartar',data={'token':self.token(preview)})

    def test_07_closed_protection_and_removed_availability(self):
        page=self.web.get(f'/admin/consignacao/entregas?network_id={self.nid}&branch_id={self.cids[0]}&target={today_local()}')
        self.assertNotIn('Salvar alterações do pedido',page.text)
        self.assertIn('não pode ser editado',page.text)
        self.web.post('/admin/consignacao/entregas',data=self.form(0,4,20))
        day=today_local()+timedelta(days=4)
        with SessionLocal() as db:
            a=db.scalar(select(Availability).where(Availability.sale_date==day));db.delete(a);db.commit()
        edit=self.form(0,4,15)
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data=edit).status_code,200)
        self.assertEqual(self.web.post('/admin/consignacao/entregas',data=self.form(0,4,16)).status_code,400)

    def test_08_correction_preserves_other_branches_and_zero(self):
        day=today_local()+timedelta(days=5)
        for idx in [0,1]:self.web.post('/admin/consignacao/entregas',data=self.form(idx,5,10))
        # Include every pending line up to the future cutoff.
        page=self.web.get(f'/admin/consignacao/apuracao?network_id={self.nid}&cutoff={day}')
        fields=set(re.findall(r'name="(sold_[0-9]+_[0-9]+)"',page.text))
        values={k:'0' for k in fields};values[f'sold_{self.cids[1]}_{self.pid}']='5'
        preview=self.web.post('/admin/consignacao/apuracao',data={'token':self.token(page),**values})
        self.assertEqual(preview.status_code,200,preview.text)
        with SessionLocal() as db:before=db.scalar(select(func.count(Receivable.id)))
        restored=self.web.post(preview.url.path+'/descartar',data={'token':self.token(preview)})
        self.assertEqual(restored.status_code,200,restored.text)
        for key,value in values.items():self.assertIn(f'name="{key}" value="{value}"',restored.text)
        self.assertIn('foram recuperados',restored.text)
        # Refresh keeps the same values; only one branch is corrected.
        self.assertIn(f'name="sold_{self.cids[1]}_{self.pid}" value="5"',self.web.get(str(restored.url)).text)
        values[f'sold_{self.cids[0]}_{self.pid}']='2'
        new=self.web.post('/admin/consignacao/apuracao',data={'token':self.token(restored),**values})
        self.assertEqual(new.status_code,200,new.text)
        with SessionLocal() as db:
            saved=json.loads(db.scalar(select(ConsignmentSettlement).order_by(ConsignmentSettlement.id.desc())).snapshot)
            actual={f"sold_{b['id']}_{p['id']}":str(p['sold']) for b in saved['branches'] for p in b['products']}
            self.assertEqual(actual,values);self.assertEqual(db.scalar(select(func.count(Receivable.id))),before)
        report=self.web.get(f'/admin/relatorios/redes?network_id={self.nid}&start={day}&end={day}')
        self.assertEqual(report.status_code,200)
        for idx in [0,1]:self.assertIn('Total geral da filial — Loja '+str(idx),report.text)

    def test_09_cleanup_and_history(self):
        day=today_local()+timedelta(days=5)
        with SessionLocal() as db:
            s=db.scalar(select(ConsignmentSettlement).where(ConsignmentSettlement.status=='PREVIA').order_by(ConsignmentSettlement.id.desc())); sid=s.id
        url=f'/admin/consignacao/fechamentos/{sid}'
        page=self.web.get(url); result=self.web.post(url+'/confirmar',data={'token':self.token(page)})
        self.assertEqual(result.status_code,200)
        history=self.web.get(f'/admin/consignacao/apuracao?network_id={self.nid}&cutoff={day}')
        self.assertIn('Consultar vendidos / perdas',history.text)
        with SessionLocal() as db:
            s=db.get(ConsignmentSettlement,sid); report=json.loads(s.snapshot)
            ids=[b['receivable_id'] for b in report['branches'] if b.get('receivable_id')]
            self.assertTrue(ids)
            r=db.get(Receivable,ids[0]);r.amount_paid=1;db.commit()
        self.assertEqual(self.web.get(url+'/limpar-teste').status_code,409)
        with SessionLocal() as db:
            db.get(Receivable,ids[0]).amount_paid=0;db.commit()
        page=self.web.get(url+'/limpar-teste'); t=self.token(page)
        self.assertEqual(self.web.post(url+'/limpar-teste',data={'token':t,'confirmation':'wrong','backup':'yes'}).status_code,400)
        self.assertEqual(self.web.post(url+'/limpar-teste',data={'token':t,'confirmation':'EXCLUIR TESTE','backup':'yes'}).status_code,200)
        with SessionLocal() as db:
            self.assertEqual(db.get(ConsignmentSettlement,sid).status,'CANCELADO_TESTE')
            for rid in ids:self.assertIsNone(db.get(Receivable,rid))
            for source in report['source']:self.assertEqual(db.get(Order,source[0]).status,'CONSIGNMENT_DELETED')
        self.assertEqual(self.legacy(),self.original)
        self.assertEqual(self.web.post(url+'/limpar-teste',data={'token':t,'confirmation':'EXCLUIR TESTE','backup':'yes'}).status_code,409)

if __name__=='__main__':unittest.main(verbosity=2)
