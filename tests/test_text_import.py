import os,sys,tempfile,pathlib,re,html
from datetime import timedelta
from decimal import Decimal
tmp=tempfile.TemporaryDirectory()
os.environ['DATABASE_URL']='sqlite:///'+str(pathlib.Path(tmp.name)/'text.db')
os.environ['ADMIN_EMAIL']='text@example.invalid';os.environ['ADMIN_PASSWORD']='test-only'
os.environ['COOKIE_SECURE']='0'
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from app.main import app
from app.models import *
from app.db import SessionLocal
from app.utils import today_local
from app.text_parser import parse_orders
import unittest

EXAMPLE='''Loja 12

18  de alface crespa
18 de alface americana
15 alface crespa hidropônico
60 cebolinha
20 salsinha
3 chicória
6 rúcula
15 couve
10 Almeirão
3 agrião

Loja 10

18  de alface crespa
18 de alface americana
15 alface crespa hidropônico
60 cebolinha
20 salsinha
3 chicória
6 rúcula
15 couve
10 Almeirão
3 agrião

Loja 09

18  de alface crespa
18 de alface americana
15 alface crespa hidropônico
60 cebolinha
20 salsinha
3 chicória
6 rúcula
15 couve
10 Almeirão
3 agrião'''

class Tests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.web=TestClient(app);cls.web.__enter__();cls.web.post('/login',data={'email':'text@example.invalid','password':'test-only'})
  with SessionLocal() as db:
   for i,name in enumerate(['Loja 12','Loja 10','Loja 09']):
    db.add(Client(company_id=1,company_name='Razao '+name,trade_name=name,document=str(11111111000100+i),email=f'{i}@example.invalid',password_hash='no-login',is_active=True))
   products=parse_orders(EXAMPLE)[0][0]['items']
   for i,(_,name,_) in enumerate(products):
    p=Product(company_id=1,code=str(i),name=name,unit='un',default_price=2,is_active=True);db.add(p);db.flush()
    for d in range(10):db.add(Availability(company_id=1,sale_date=today_local()+timedelta(days=d),product_id=p.id,stock_limit=1000))
   db.commit()
 @classmethod
 def tearDownClass(cls):cls.web.__exit__(None,None,None);tmp.cleanup()
 def analyze(self,source,offset=0):
  return self.web.post('/admin/importar-texto/analisar',data={'source':source,'target':str(today_local()+timedelta(days=offset))})
 def token(self,r):
  return html.unescape(re.search('name="token" value="([^"]+)"',r.text).group(1))
 def test_01_example_and_replay(self):
  r=self.analyze(EXAMPLE);self.assertEqual(r.status_code,200)
  token=self.token(r)
  with SessionLocal() as db:self.assertEqual(db.scalar(select(func.count(Order.id))),0)
  r=self.web.post('/admin/importar-texto/confirmar',data={'token':token});self.assertEqual(r.status_code,200)
  self.web.post('/admin/importar-texto/confirmar',data={'token':token})
  with SessionLocal() as db:
   self.assertEqual(db.scalar(select(func.count(Order.id))),3)
   self.assertEqual(db.scalar(select(func.count(OrderItem.id))),30)
   self.assertEqual(db.scalar(select(func.sum(OrderItem.quantity))),504)
   self.assertEqual(db.scalar(select(func.sum(Receivable.amount))),1008)
  r=self.analyze(EXAMPLE);self.assertNotIn('name="token"',r.text);self.assertIn('já tem pedido',r.text)
 def test_02_missing_and_ambiguous(self):
  r=self.analyze('Loja inexistente\n1 couve',1);self.assertIn('cliente não encontrado',r.text)
  r=self.analyze('Loja 12\n1 produto desconhecido',1);self.assertIn('não encontrado',r.text)
  with SessionLocal() as db:
   c=Client(company_id=1,company_name='Duplicada',trade_name='Loja 12',email='dup@example.invalid',password_hash='x');db.add(c);db.commit();cid=c.id
  r=self.analyze('Loja 12\n1 couve',1);self.assertIn('ambíguo',r.text);self.assertNotIn('name="token"',r.text)
  r=self.analyze('CNPJ: 11.111.111/0001-00\n1 couve',1);self.assertIn('name="token"',r.text)
  with SessionLocal() as db:db.delete(db.get(Client,cid));db.commit()
 def test_03_combined_stock_and_recheck(self):
  with SessionLocal() as db:
   a=db.scalar(select(Availability).join(Product).where(Product.name=='cebolinha',Availability.sale_date==today_local()+timedelta(days=2)));a.stock_limit=100;db.commit()
  r=self.analyze(EXAMPLE,2);self.assertIn('saldo insuficiente',r.text);self.assertNotIn('name="token"',r.text)
  r=self.analyze('Loja 12\n20 cebolinha',3);token=self.token(r)
  with SessionLocal() as db:
   a=db.scalar(select(Availability).join(Product).where(Product.name=='cebolinha',Availability.sale_date==today_local()+timedelta(days=3)));a.stock_limit=0;db.commit()
  r=self.web.post('/admin/importar-texto/confirmar',data={'token':token});self.assertEqual(r.status_code,409);self.assertIn('esgotado',r.text)
 def test_04_unavailable_price_and_invalid_qty(self):
  with SessionLocal() as db:
   a=db.scalar(select(Availability).join(Product).where(Product.name=='couve',Availability.sale_date==today_local()+timedelta(days=4)));db.delete(a);db.commit()
  self.assertIn('não disponível',self.analyze('Loja 12\n1 couve',4).text)
  r=self.analyze('Loja 12\n1 couve',5);token=self.token(r)
  with SessionLocal() as db:
   a=db.scalar(select(Availability).join(Product).where(Product.name=='couve',Availability.sale_date==today_local()+timedelta(days=5)));a.price_override=4;db.commit()
  self.assertEqual(self.web.post('/admin/importar-texto/confirmar',data={'token':token}).status_code,409)
  for q in ['-1','1.5','0']:
   self.assertNotIn('name="token"',self.analyze(f'Loja 12\n{q} couve',5).text)
 def test_05_normalization_duplicate_and_auth(self):
  self.assertIn('name="token"',self.analyze('loja 12\n2 DE CHICORIA',6).text)
  self.assertIn('cliente repetido',self.analyze('Loja 12\n1 couve\nLoja 12\n1 couve',6).text)
  self.assertEqual(TestClient(app).get('/admin/importar-texto',follow_redirects=False).status_code,303)
  self.assertEqual(self.web.post('/admin/importar-texto/confirmar',data={'token':'invalid'}).status_code,400)
if __name__=='__main__':unittest.main(verbosity=2)
