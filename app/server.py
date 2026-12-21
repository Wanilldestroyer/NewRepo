"""Учебный сервер страховой компании. Только локальный демонстрационный запуск."""
import argparse
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parent


class ApiError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def fail(condition, message, status=422):
    if condition:
        raise ApiError(status, message)


def text_value(data, key, minimum=1, maximum=250):
    value = data.get(key)
    fail(not isinstance(value, str), f'Поле {key} должно быть строкой')
    value = value.strip()
    fail(not minimum <= len(value) <= maximum, f'Недопустимая длина поля {key}')
    return value


def integer(data, key):
    value = data.get(key)
    fail(type(value) is not int or value < 1, f'Поле {key} должно быть положительным целым числом')
    return value


def money(data, key):
    value = data.get(key)
    fail(not isinstance(value, str) or not re.fullmatch(r'\d{1,9}(\.\d{1,2})?', value),
         f'Поле {key}: сумма от 0.01 до 999999999.99, до двух знаков после точки')
    try:
        cents = int(Decimal(value) * 100)
    except (InvalidOperation, ValueError):
        raise ApiError(422, 'Некорректная сумма')
    fail(cents <= 0, 'Сумма должна быть положительной')
    return cents


def iso_date(data, key):
    value = text_value(data, key, 10, 10)
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ApiError(422, f'Поле {key}: неверная дата')
    fail(parsed.isoformat() != value, 'Используйте дату ГГГГ-ММ-ДД')
    return value


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 200000).hex()
    return salt + ':' + digest


def connect(path):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.create_function('casefold', 1, lambda value: str(value).casefold())
    db.execute('PRAGMA foreign_keys=ON')
    return db


def initialize(path, demo=False):
    db = connect(path)
    try:
        db.executescript((ROOT / 'schema.sql').read_text(encoding='utf-8'))
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM users LIMIT 1').fetchone():
            for login, role in [('admin', 'admin'), ('agent', 'agent'), ('viewer', 'viewer')]:
                db.execute('INSERT INTO users(login,password_hash,role) VALUES(?,?,?)',
                           (login, password_hash('Demo-2026!'), role))
        if not db.execute('SELECT 1 FROM products LIMIT 1').fetchone():
            db.executemany('INSERT INTO products(name,rate_bp) VALUES(?,?)',
                           [('Имущество', 120), ('Автомобиль', 150), ('Путешествие', 200)])
        if demo and not db.execute('SELECT 1 FROM clients LIMIT 1').fetchone():
            db.executemany('INSERT INTO clients(full_name,phone,email) VALUES(?,?,?)', [
                ('Иванов Алексей Сергеевич', '+70000000001', 'ivanov@example.test'),
                ('Петрова Мария Игоревна', '+70000000002', 'petrova@example.test'),
                ('Смирнов Павел Олегович', '+70000000003', 'smirnov@example.test')])
            for n,c,p,obj,total,rate,premium,status in [
                ('СК-2026-0001',1,1,'Квартира, учебный адрес 1',100000000,120,1200000,'active'),
                ('СК-2026-0002',2,2,'Автомобиль, учебный номер 002',50000000,150,750000,'active'),
                ('СК-2026-0003',3,3,'Учебная поездка',10000000,200,200000,'draft')]:
                db.execute('''INSERT INTO policies(number,client_id,product_id,object_description,start_date,
                    end_date,sum_cents,rate_bp,premium_cents,status,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,1)''',
                    (n,c,p,obj,'2026-01-01','2026-12-31',total,rate,premium,status))
            db.executemany('INSERT INTO payments(policy_id,amount_cents,receipt,paid_date,created_by) VALUES(?,?,?,?,1)',
                           [(1,1200000,'DEMO-001','2026-01-01'),(2,750000,'DEMO-002','2026-01-01')])
            db.execute('''INSERT INTO claims(policy_id,event_date,description,requested_cents,created_by)
                          VALUES(1,'2026-11-10','Повреждение отделки, учебный случай',1500000,2)''')
        db.execute('COMMIT')
    except Exception:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise
    finally:
        db.close()


def row(db, table, pk):
    # table is chosen only by server code, never from request parameters.
    found = db.execute(f'SELECT * FROM {table} WHERE id=?', (pk,)).fetchone()
    fail(found is None, 'Запись не найдена', 404)
    return found


def audit(db, user, action, entity, pk):
    db.execute('INSERT INTO audit_log(user_id,action,entity,entity_id) VALUES(?,?,?,?)',
               (user['id'], action, entity, pk))


def summary(db):
    totals = dict(db.execute('''SELECT COUNT(*) AS policies,
        COALESCE(SUM(CASE WHEN status!='cancelled' THEN premium_cents ELSE 0 END),0) AS premium_cents,
        COALESCE(SUM(status='active'),0) AS active FROM policies''').fetchone())
    totals['paid_cents'] = db.execute('SELECT COALESCE(SUM(amount_cents),0) FROM payments').fetchone()[0]
    totals['debt_cents'] = totals['premium_cents'] - totals['paid_cents']
    totals['claim_paid_cents'] = db.execute("SELECT COALESCE(SUM(approved_cents),0) FROM claims WHERE status='paid'").fetchone()[0]
    totals['open_claims'] = db.execute("SELECT COUNT(*) FROM claims WHERE status IN ('registered','approved')").fetchone()[0]
    return totals


class Handler(BaseHTTPRequestHandler):
    server_version = 'InsuranceDemo/1.0'

    def log_message(self, fmt, *args):
        pass

    def send(self, status, payload, content_type='application/json; charset=utf-8'):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request()

    def do_PUT(self):
        self.handle_request()

    def handle_request(self):
        db = None
        try:
            parsed = urlsplit(self.path)
            path = parsed.path
            if self.command == 'GET' and path in ('/', '/app.js', '/style.css'):
                name, mime = {'/': ('index.html','text/html'), '/app.js': ('app.js','application/javascript'),
                              '/style.css': ('style.css','text/css')}[path]
                return self.send(200, (ROOT/'static'/name).read_bytes(), mime+'; charset=utf-8')
            fail(not path.startswith('/api/'), 'Адрес не найден', 404)
            data = {}
            if self.command != 'GET':
                fail(self.headers.get('Content-Type','').split(';')[0] != 'application/json', 'Требуется application/json',415)
                try:
                    length = int(self.headers.get('Content-Length','0'))
                except ValueError:
                    raise ApiError(400, 'Некорректная длина запроса')
                fail(not 0 < length <= 65536, 'Недопустимый размер запроса',413)
                try:
                    data = json.loads(self.rfile.read(length))
                except (ValueError, UnicodeError):
                    raise ApiError(400, 'Некорректный JSON')
                fail(not isinstance(data, dict), 'Ожидается объект JSON',400)
            db = connect(self.server.db_path)
            db.execute('BEGIN' if self.command == 'GET' else 'BEGIN IMMEDIATE')
            status, result = self.dispatch(db, path, parse_qs(parsed.query), data)
            db.execute('COMMIT')
            self.send(status, result)
        except ApiError as exc:
            self.send(exc.status, {'error': exc.message})
        except sqlite3.IntegrityError:
            self.send(409, {'error':'Нарушение уникальности или связи данных'})
        except sqlite3.OperationalError:
            self.send(503, {'error':'База данных временно недоступна'})
        except Exception:
            import traceback
            traceback.print_exc()
            self.send(500, {'error':'Внутренняя ошибка сервера'})
        finally:
            if db:
                if db.in_transaction:
                    db.execute('ROLLBACK')
                db.close()

    def dispatch(self, db, path, query, data):
        method = self.command
        if path == '/api/login' and method == 'POST':
            login = text_value(data,'login',1,40)
            password = text_value(data,'password',1,128)
            user = db.execute('SELECT * FROM users WHERE login=?',(login,)).fetchone()
            fail(user is None, 'Неверный логин или пароль',401)
            salt = user['password_hash'].split(':')[0]
            fail(not hmac.compare_digest(password_hash(password,salt),user['password_hash']), 'Неверный логин или пароль',401)
            token = secrets.token_urlsafe(32)
            db.execute('DELETE FROM sessions WHERE expires_at<=?',(int(time.time()),))
            db.execute('INSERT INTO sessions VALUES(?,?,?)',
                       (hashlib.sha256(token.encode()).hexdigest(),user['id'],int(time.time())+28800))
            return 200, {'token':token, 'login':user['login'], 'role':user['role']}
        token = self.headers.get('Authorization','').removeprefix('Bearer ')
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        user = db.execute('''SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id
                             WHERE s.token_hash=? AND s.expires_at>?''',(token_hash,int(time.time()))).fetchone()
        fail(user is None, 'Войдите в систему',401)
        if path == '/api/logout' and method == 'POST':
            db.execute('DELETE FROM sessions WHERE token_hash=?',(token_hash,))
            return 200, {'ok':True}
        if method == 'GET':
            if path == '/api/report':
                return 200, summary(db)
            if path == '/api/clients':
                search = query.get('q',[''])[0].strip()[:120]
                # instr performs literal substring matching, so % and _ are not wildcards.
                return 200, [dict(r) for r in db.execute('''SELECT * FROM clients WHERE instr(casefold(full_name),casefold(?))>0
                    OR instr(phone,?)>0 ORDER BY id DESC''',(search,search))]
            if path == '/api/products':
                return 200, [dict(r) for r in db.execute('SELECT * FROM products ORDER BY id')]
            if path == '/api/policies':
                return 200, [dict(r) for r in db.execute('''SELECT p.*,c.full_name,pr.name AS product_name,
                    COALESCE((SELECT SUM(amount_cents) FROM payments WHERE policy_id=p.id),0) AS paid_cents
                    FROM policies p JOIN clients c ON c.id=p.client_id JOIN products pr ON pr.id=p.product_id
                    ORDER BY p.id DESC''')]
            if path == '/api/payments':
                return 200, [dict(r) for r in db.execute('''SELECT x.*,p.number FROM payments x
                    JOIN policies p ON p.id=x.policy_id ORDER BY x.id DESC''')]
            if path == '/api/claims':
                return 200, [dict(r) for r in db.execute('''SELECT c.*,p.number FROM claims c
                    JOIN policies p ON p.id=c.policy_id ORDER BY c.id DESC''')]
            if path == '/api/audit':
                fail(user['role'] != 'admin','Недостаточно прав',403)
                return 200, [dict(r) for r in db.execute('''SELECT a.*,u.login FROM audit_log a
                    JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 200''')]
            raise ApiError(404,'Адрес не найден')
        fail(user['role'] == 'viewer','Доступ только для чтения',403)
        if path == '/api/clients' and method == 'POST':
            name, phone, email = self.client_fields(data)
            pk = db.execute('INSERT INTO clients(full_name,phone,email) VALUES(?,?,?)',(name,phone,email)).lastrowid
            audit(db,user,'create','client',pk)
            return 201, dict(row(db,'clients',pk))
        match = re.fullmatch(r'/api/clients/(\d+)',path)
        if match and method == 'PUT':
            pk=int(match[1]); row(db,'clients',pk)
            name, phone, email = self.client_fields(data)
            changed = db.execute('''UPDATE clients SET full_name=?,phone=?,email=?,version=version+1
                WHERE id=? AND version=?''',(name,phone,email,pk,integer(data,'version'))).rowcount
            fail(not changed,'Карточка изменена другим сотрудником. Обновите список',409)
            audit(db,user,'update','client',pk)
            return 200, dict(row(db,'clients',pk))
        if path == '/api/policies' and method == 'POST':
            client = row(db,'clients',integer(data,'client_id'))
            product = row(db,'products',integer(data,'product_id'))
            start,end = iso_date(data,'start_date'),iso_date(data,'end_date')
            fail(end<start,'Окончание не может быть раньше начала')
            total=money(data,'sum'); premium=int((Decimal(total)*product['rate_bp']/10000).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
            fail(premium<1,'Расчётная премия меньше одной копейки')
            pk=db.execute('''INSERT INTO policies(number,client_id,product_id,object_description,start_date,end_date,
                sum_cents,rate_bp,premium_cents,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)''',
                (text_value(data,'number',3,40),client['id'],product['id'],text_value(data,'object_description',3,250),
                 start,end,total,product['rate_bp'],premium,user['id'])).lastrowid
            audit(db,user,'create','policy',pk)
            return 201, dict(row(db,'policies',pk))
        match=re.fullmatch(r'/api/policies/(\d+)/(activate|cancel)',path)
        if match and method=='POST':
            pk=int(match[1]); policy=row(db,'policies',pk)
            paid=db.execute('SELECT COALESCE(SUM(amount_cents),0) FROM payments WHERE policy_id=?',(pk,)).fetchone()[0]
            fail(policy['status']!='draft','Переход разрешён только из черновика',409)
            if match[2]=='activate':
                fail(paid!=policy['premium_cents'],'Для активации требуется полная оплата',409)
                status='active'
            else:
                fail(paid!=0,'Оплаченный черновик нельзя отменить',409)
                status='cancelled'
            db.execute('UPDATE policies SET status=? WHERE id=?',(status,pk))
            audit(db,user,status,'policy',pk)
            return 200, dict(row(db,'policies',pk))
        if path=='/api/payments' and method=='POST':
            pk=integer(data,'policy_id'); policy=row(db,'policies',pk)
            fail(policy['status']=='cancelled','Полис отменён',409)
            amount=money(data,'amount')
            paid=db.execute('SELECT COALESCE(SUM(amount_cents),0) FROM payments WHERE policy_id=?',(pk,)).fetchone()[0]
            fail(paid+amount>policy['premium_cents'],'Платёж превышает остаток премии',409)
            payment_date=iso_date(data,'paid_date')
            fail(payment_date>date.today().isoformat(),'Дата платежа не может быть в будущем')
            receipt=text_value(data,'receipt',3,60)
            payment_id=db.execute('''INSERT INTO payments(policy_id,amount_cents,receipt,paid_date,created_by)
                VALUES(?,?,?,?,?)''',(pk,amount,receipt,payment_date,user['id'])).lastrowid
            audit(db,user,'create','payment',payment_id)
            return 201, dict(row(db,'payments',payment_id))
        if path=='/api/claims' and method=='POST':
            pk=integer(data,'policy_id'); policy=row(db,'policies',pk)
            fail(policy['status']!='active','Требуется активированный полис',409)
            event=iso_date(data,'event_date')
            fail(not policy['start_date']<=event<=policy['end_date'],'Дата события вне срока страхования')
            fail(event>date.today().isoformat(),'Дата события не может быть в будущем')
            requested=money(data,'requested')
            fail(requested>policy['sum_cents'],'Заявленная сумма превышает страховую сумму')
            claim_id=db.execute('''INSERT INTO claims(policy_id,event_date,description,requested_cents,created_by)
                VALUES(?,?,?,?,?)''',(pk,event,text_value(data,'description',5,1000),requested,user['id'])).lastrowid
            audit(db,user,'create','claim',claim_id)
            return 201, dict(row(db,'claims',claim_id))
        match=re.fullmatch(r'/api/claims/(\d+)/(approve|reject|pay)',path)
        if match and method=='POST':
            fail(user['role']!='admin','Решение доступно администратору',403)
            pk=int(match[1]); claim=row(db,'claims',pk); action=match[2]
            if action=='pay':
                fail(claim['status']!='approved','Выплата возможна после одобрения',409)
                db.execute("UPDATE claims SET status='paid' WHERE id=?",(pk,))
            else:
                fail(claim['status']!='registered','Решение по случаю уже принято',409)
                note=text_value(data,'decision_note',5,500)
                approved=0
                if action=='approve':
                    approved=money(data,'approved')
                    fail(approved>claim['requested_cents'],'Одобрение превышает заявленную сумму')
                    used=db.execute("SELECT COALESCE(SUM(approved_cents),0) FROM claims WHERE policy_id=? AND status IN ('approved','paid')",(claim['policy_id'],)).fetchone()[0]
                    policy=row(db,'policies',claim['policy_id'])
                    fail(used+approved>policy['sum_cents'],'Исчерпан совокупный лимит по полису',409)
                db.execute('UPDATE claims SET status=?,approved_cents=?,decision_note=? WHERE id=?',
                           ('approved' if action=='approve' else 'rejected',approved,note,pk))
            audit(db,user,action,'claim',pk)
            return 200,dict(row(db,'claims',pk))
        raise ApiError(404,'Адрес не найден')

    @staticmethod
    def client_fields(data):
        name=text_value(data,'full_name',2,120)
        phone=text_value(data,'phone',12,12)
        fail(not re.fullmatch(r'\+7\d{10}',phone),'Телефон: +7 и десять цифр')
        email=text_value(data,'email',0,120)
        fail(bool(email) and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email),'Некорректный email')
        return name,phone,email


def make_server(db_path,port=8000):
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.db_path=str(db_path)
    return server


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',default=str(ROOT/'insurance.db'))
    parser.add_argument('--port',type=int,default=8000)
    parser.add_argument('--demo',action='store_true')
    args=parser.parse_args()
    initialize(args.db,args.demo)
    http=make_server(args.db,args.port)
    print(f'http://127.0.0.1:{http.server_port} | admin / agent / viewer | Demo-2026!',flush=True)
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        http.server_close()
