import hmac, json, os, re, secrets, threading, time, urllib.error, urllib.parse, urllib.request
from flask import Flask, jsonify, request, send_file

API_KEY = os.environ.get('API_KEY', '')
ADMIN_USER = os.environ.get('ADMIN_USER', 'ShadowXcheatZz')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', '')
PROXY = os.environ.get('TRUST_PROXY') == '1'
BASE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(os.environ.get('DATA_DIR', BASE), 'data.json')
if not API_KEY or len(ADMIN_PASSWORD) < 10:
    raise SystemExit('Set API_KEY, and ADMIN_PASSWORD with 10+ characters')

app = Flask(__name__, static_folder=None)
app.config['MAX_CONTENT_LENGTH'] = 2000
lock = threading.RLock()
busy, hits, fails, sessions = set(), {}, {}, {}
db = {'codes': {}, 'history': [], 'name': 'SHADOWXCHEATZZ'}
PG = os.environ.get('DATABASE_URL')  # set automatically by Heroku Postgres

def query(sql, args=None):
    import psycopg
    with psycopg.connect(PG) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchone() if cur.description else None

if PG:
    query('CREATE TABLE IF NOT EXISTS store (id int PRIMARY KEY, data text NOT NULL)')
    row = query('SELECT data FROM store WHERE id = 1')
    if row:
        db = json.loads(row[0])
elif os.path.exists(FILE):
    with open(FILE) as f:
        db = json.load(f)

class Fail(Exception):
    pass

def save():
    with lock:
        if PG:
            query('INSERT INTO store VALUES (1, %s) ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data', (json.dumps(db),))
            return
        with open(FILE + '.tmp', 'w') as f:
            json.dump(db, f)
        os.replace(FILE + '.tmp', FILE)

def api(path, uid):
    url = f'https://fflikes.ucbot.net{path}?' + urllib.parse.urlencode({'api_key': API_KEY, 'uid': uid})
    req = urllib.request.Request(url, headers={'User-Agent': 'likes-site'})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)

def usable(code):
    item = db['codes'].get(code)
    if not item:
        raise Fail('That code does not exist.')
    if item['status'] != 'unused':
        raise Fail('That code is already used.' if item['status'] == 'used' else 'This code needs a check by the admin.')
    return item

def check_id(uid):
    if not re.fullmatch(r'[0-9]{7,15}', uid):
        raise Fail('The ID must be 7 to 15 digits.')
    _, body = api('/check-id', uid)
    if not body.get('success'):
        raise Fail('Could not check this ID. Please try again.')
    return body['data']

def send(code, uid):
    with lock:
        item = usable(code)
        if code in busy or uid in busy:
            raise Fail('Already sending. Please wait.')
        busy.update({code, uid})
    try:
        info, amount = check_id(uid), item['likes']
        if not info['eligible_now'] or info['remaining_likes_capacity'] < amount:
            raise Fail('This ID cannot receive that many likes today. Your code is still safe.')
        item.update(status='review', uid=uid)  # stays "review" if the result is unknown
        save()
        status, body = api('/like200' if amount == 200 else '/like', uid)
        d = body.get('data') or {}
        given = int(d.get('LikesGivenByAPI') or 0) if body.get('success') and d.get('status') == 1 else 0
        if not given:
            if status < 500 or d.get('status') == 2:
                item['status'] = 'unused'
                save()
                raise Fail('No likes were sent. Your code is still safe.')
            raise Fail('Result unknown. Contact the admin with your code.')
        left = max(amount - given, 0)
        out = dict(name=d.get('PlayerNickname'), uid=uid, region=d.get('server_name'),
                   before=d.get('LikesbeforeCommand'), after=d.get('LikesafterCommand'), given=given, left=left)
        with lock:
            item.update(status='unused' if left else 'used', likes=left or amount)
            db['history'].insert(0, dict(out, code=code, time=int(time.time() * 1000)))
            save()
        return out
    finally:
        with lock:
            busy.difference_update({code, uid})

def admin(b, ip):
    now, sid, cookie = time.time(), request.cookies.get('sid', ''), None
    if b.get('action') == 'logout':
        sessions.pop(sid, None)
        return {}, ('', 0)
    if sessions.get(sid, 0) < now:
        if not b.get('password'):
            raise Fail('Please log in.')
        with lock:
            n, until = fails.get(ip, (0, 0))
            if until < now:
                n, until = 0, now + 900
            if n >= 5:
                raise Fail('Too many wrong logins. Try again in 15 minutes.')
            ok_user = hmac.compare_digest(str(b.get('username')).encode(), ADMIN_USER.encode())
            ok_pass = hmac.compare_digest(str(b['password']).encode(), ADMIN_PASSWORD.encode())
            if not (ok_user and ok_pass):
                fails[ip] = (n + 1, until)
                raise Fail('Wrong username or password.')
            fails.pop(ip, None)
        sid = secrets.token_hex(32)
        sessions[sid] = now + 3600
        cookie = (sid, 3600)
    with lock:
        action, code = b.get('action'), str(b.get('code'))
        if action == 'create':
            for _ in range(min(max(int(b.get('count') or 1), 1), 100)):
                db['codes']['FF-' + secrets.token_hex(5).upper()] = {'likes': 200 if str(b.get('likes')) == '200' else 100, 'status': 'unused'}
        if code in db['codes'] and code not in busy:
            if action == 'delete':
                del db['codes'][code]
            elif action == 'reset' and db['codes'][code]['status'] == 'review':
                db['codes'][code]['status'] = 'unused'
        if action == 'name':
            db['name'] = str(b.get('name') or '').strip()[:20] or db['name']
        save()
        return json.loads(json.dumps(db)), cookie

@app.get('/')
def home():
    return send_file(os.path.join(BASE, 'index.html'))

@app.get('/api/name')
def site_name():
    return jsonify(name=db['name'])

@app.post('/api/<route>')
def handle(route):
    ip = request.remote_addr
    if PROXY:
        ip = request.headers.get('X-Forwarded-For', ip).split(',')[-1].strip()
    try:
        with lock:
            minute = int(time.time() // 60)
            last, n = hits.get(ip, (minute, 0))
            n = n + 1 if last == minute else 1
            hits[ip] = (minute, n)
        if n > 40:
            raise Fail('Too many tries. Wait one minute.')
        b = request.get_json()
        code, uid = str(b.get('code', '')).strip().upper(), str(b.get('uid', ''))
        cookie = None
        if route == 'redeem':
            out = {'likes': usable(code)['likes']}
        elif route == 'check':
            usable(code)
            d = check_id(uid)
            out = dict(name=d['name'], uid=d['uid'], likes=d['current_likes'], capacity=d['remaining_likes_capacity'],
                       eligible=d['eligible_now'], eligibleAt=d.get('eligible_at'))
        elif route == 'send':
            out = send(code, uid)
        elif route == 'admin':
            out, cookie = admin(b, ip)
        else:
            raise Fail('Not found.')
        res = jsonify(out)
        if cookie:
            secure = PROXY and request.headers.get('X-Forwarded-Proto') == 'https'
            res.set_cookie('sid', cookie[0], max_age=cookie[1], httponly=True, samesite='Strict', secure=secure)
        return res
    except Fail as e:
        return jsonify(error=str(e)), 400
    except Exception:
        app.logger.error('Request failed on %s', route)
        return jsonify(error='Something went wrong. Please try again.'), 400

@app.after_request
def headers(res):
    res.headers.update({
        'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
        'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store',
        'Content-Security-Policy': "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; frame-ancestors 'none'; base-uri 'none'"})
    return res
