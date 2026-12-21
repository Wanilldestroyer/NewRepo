"""Проверка публичного HTTP API на отдельной временной базе."""
import concurrent.futures
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import urllib.parse
from pathlib import Path
import server


class InsuranceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.db_path=Path(cls.temp.name)/'tests.db'
        server.initialize(cls.db_path)
        cls.http=server.make_server(cls.db_path,0)
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True)
        cls.thread.start()
        cls.url=f'http://127.0.0.1:{cls.http.server_port}/api'

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown();cls.http.server_close();cls.thread.join();cls.temp.cleanup()

    def setUp(self):
        db=server.connect(self.db_path)
        for table in ['audit_log','claims','payments','policies','clients','sessions']:
            db.execute(f'DELETE FROM {table}')
        db.close()
        self.token=self.login('admin')
        self.client=self.call('/clients','POST',{'full_name':'Тестовый Клиент','phone':'+70000000011','email':''})[1]

    def call(self,path,method='GET',data=None,token='default'):
        headers={'Content-Type':'application/json'}
        actual=self.token if token=='default' else token
        if actual:headers['Authorization']='Bearer '+actual
        request=urllib.request.Request(self.url+path,headers=headers,method=method,
                                      data=None if data is None else json.dumps(data).encode())
        try:
            response=urllib.request.urlopen(request)
        except urllib.error.HTTPError as exc:
            response=exc
        with response:
            return response.status,json.load(response)

    def login(self,login):
        status,result=self.call('/login','POST',{'login':login,'password':'Demo-2026!'},token=None)
        self.assertEqual(status,200)
        return result['token']

    def policy(self,number='TST-001',amount='1000000.00',**extra):
        data={'number':number,'client_id':self.client['id'],'product_id':1,'object_description':'Учебная квартира',
              'start_date':'2026-01-01','end_date':'2026-12-31','sum':amount,**extra}
        return self.call('/policies','POST',data)

    def pay(self,policy,amount='12000.00',receipt='TST-R001'):
        return self.call('/payments','POST',{'policy_id':policy['id'],'amount':amount,'receipt':receipt,'paid_date':'2026-01-01'})

    def active(self):
        status,p=self.policy();self.assertEqual(status,201)
        self.assertEqual(self.pay(p)[0],201)
        self.assertEqual(self.call(f"/policies/{p['id']}/activate",'POST',{})[0],200)
        return p

    def claim(self,p,amount='10000.00',event='2026-02-01'):
        return self.call('/claims','POST',{'policy_id':p['id'],'requested':amount,'event_date':event,'description':'Повреждение имущества'})

    def test_01_unauthorized(self):
        self.assertEqual(self.call('/policies',token=None)[0],401)

    def test_02_bad_password(self):
        self.assertEqual(self.call('/login','POST',{'login':'admin','password':'incorrect'},None)[0],401)

    def test_03_viewer_cannot_write(self):
        token=self.login('viewer')
        self.assertEqual(self.call('/clients','POST',{'full_name':'Тест','phone':'+70000000012','email':''},token)[0],403)
        self.assertEqual(self.call('/policies',token=token)[0],200)

    def test_04_duplicate_phone(self):
        self.assertEqual(self.call('/clients','POST',{'full_name':'Другой Клиент','phone':'+70000000011','email':''})[0],409)

    def test_05_stale_client_version(self):
        data={**self.client,'full_name':'Новое имя'}
        self.assertEqual(self.call(f"/clients/{self.client['id']}",'PUT',data)[0],200)
        self.assertEqual(self.call(f"/clients/{self.client['id']}",'PUT',data)[0],409)

    def test_06_premium_rounding(self):
        status,p=self.policy(amount='100.42')
        self.assertEqual(status,201);self.assertEqual(p['premium_cents'],121)

    def test_07_wrong_dates(self):
        self.assertEqual(self.policy(end_date='2025-12-31')[0],422)
        self.assertEqual(self.policy(start_date='2026-02-30')[0],422)

    def test_08_duplicate_policy(self):
        self.assertEqual(self.policy()[0],201);self.assertEqual(self.policy()[0],409)

    def test_09_activation_requires_full_payment(self):
        _,p=self.policy();self.pay(p,'6000.00')
        self.assertEqual(self.call(f"/policies/{p['id']}/activate",'POST',{})[0],409)
        self.pay(p,'6000.00','TST-R002')
        self.assertEqual(self.call(f"/policies/{p['id']}/activate",'POST',{})[0],200)

    def test_10_overpayment_rollback(self):
        _,p=self.policy();self.assertEqual(self.pay(p,'12000.01')[0],409)
        self.assertEqual(self.call('/payments')[1],[])

    def test_11_repeated_receipt(self):
        _,p=self.policy();self.pay(p,'1000.00')
        self.assertEqual(self.pay(p,'1000.00')[0],409)
        self.assertEqual(len(self.call('/payments')[1]),1)

    def test_12_concurrent_payments(self):
        _,p=self.policy()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            futures=[pool.submit(self.pay,p,'8000.00',f'RACE-{i}') for i in range(2)]
            statuses=sorted(f.result()[0] for f in futures)
        self.assertEqual(statuses,[201,409])
        self.assertEqual(self.call('/report')[1]['paid_cents'],800000)

    def test_13_cancel_rules(self):
        _,p=self.policy();self.assertEqual(self.call(f"/policies/{p['id']}/cancel",'POST',{})[0],200)
        self.assertEqual(self.pay(p)[0],409)
        _,p=self.policy(number='TST-002');self.pay(p,'1000.00')
        self.assertEqual(self.call(f"/policies/{p['id']}/cancel",'POST',{})[0],409)

    def test_14_claim_requires_active_policy(self):
        _,p=self.policy();self.assertEqual(self.claim(p)[0],409)

    def test_15_claim_date_boundaries(self):
        p=self.active()
        self.assertEqual(self.claim(p,event='2025-12-31')[0],422)
        self.assertEqual(self.claim(p,event='2026-01-01')[0],201)

    def test_16_claim_exceeds_insured_sum(self):
        p=self.active();self.assertEqual(self.claim(p,'1000000.01')[0],422)

    def test_17_agent_cannot_approve(self):
        p=self.active();_,c=self.claim(p)
        self.assertEqual(self.call(f"/claims/{c['id']}/approve",'POST',{'approved':'10000.00','decision_note':'Документы проверены'},self.login('agent'))[0],403)

    def test_18_claim_lifecycle(self):
        p=self.active();_,c=self.claim(p)
        endpoint=f"/claims/{c['id']}"
        self.assertEqual(self.call(endpoint+'/pay','POST',{})[0],409)
        self.assertEqual(self.call(endpoint+'/approve','POST',{'approved':'9000.00','decision_note':'Документы проверены'})[0],200)
        self.assertEqual(self.call(endpoint+'/pay','POST',{})[0],200)
        self.assertEqual(self.call(endpoint+'/pay','POST',{})[0],409)
        self.assertEqual(self.call('/report')[1]['claim_paid_cents'],900000)

    def test_19_aggregate_claim_limit(self):
        p=self.active()
        for amount,expected in [('600000.00',200),('500000.00',409)]:
            _,c=self.claim(p,amount)
            self.assertEqual(self.call(f"/claims/{c['id']}/approve",'POST',{'approved':amount,'decision_note':'Документы проверены'})[0],expected)

    def test_20_reject_requires_reason(self):
        p=self.active();_,c=self.claim(p)
        self.assertEqual(self.call(f"/claims/{c['id']}/reject",'POST',{'decision_note':''})[0],422)
        self.assertEqual(self.call(f"/claims/{c['id']}/reject",'POST',{'decision_note':'Событие не подтверждено'})[0],200)

    def test_21_foreign_key(self):
        self.assertEqual(self.policy(client_id=999999)[0],404)
        db=server.connect(self.db_path)
        try:
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        finally:db.close()

    def test_22_report_reconciles(self):
        _,p=self.policy();self.pay(p,'3500.00')
        report=self.call('/report')[1]
        self.assertEqual((report['premium_cents'],report['paid_cents'],report['debt_cents']),(1200000,350000,850000))

    def test_23_sql_injection_is_data(self):
        name="Клиент'); DROP TABLE clients; --"
        status,_=self.call('/clients','POST',{'full_name':name,'phone':'+70000000012','email':''})
        self.assertEqual(status,201);self.assertEqual(len(self.call('/clients')[1]),2)
        matches=self.call('/clients?q='+urllib.parse.quote('клиент'))[1]
        self.assertEqual(len(matches),2)
        self.assertEqual(self.call('/clients?q=%25')[1],[])

    def test_24_invalid_money_types(self):
        for amount in ['0','-1','1.001','NaN','1e6',100]:
            with self.subTest(amount=amount):self.assertEqual(self.policy(amount=amount)[0],422)

    def test_25_logout_revokes_token(self):
        self.assertEqual(self.call('/logout','POST',{})[0],200)
        self.assertEqual(self.call('/policies')[0],401)

    def test_26_audit_and_access(self):
        self.policy();log=self.call('/audit')[1]
        self.assertTrue(any(x['entity']=='policy' and x['action']=='create' for x in log))
        self.assertEqual(self.call('/audit',token=self.login('agent'))[0],403)

    def test_27_empty_and_invalid_json(self):
        request=urllib.request.Request(self.url+'/clients',method='POST',data=b'{',headers={'Content-Type':'application/json','Authorization':'Bearer '+self.token})
        with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(request)
        self.assertEqual(error.exception.code,400)

    def test_28_persistence_on_reconnect(self):
        _,p=self.policy();db=server.connect(self.db_path)
        try:self.assertEqual(db.execute('SELECT number FROM policies WHERE id=?',(p['id'],)).fetchone()[0],'TST-001')
        finally:db.close()


if __name__=='__main__':
    unittest.main(verbosity=2)
