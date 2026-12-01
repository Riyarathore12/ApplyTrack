import os, sqlite3, secrets, csv, io, uuid
from pathlib import Path
from flask import Flask, request, session, jsonify, render_template, send_file
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import date, timedelta
app=Flask(__name__); app.secret_key=os.environ.get('SECRET_KEY') or secrets.token_hex(32)
app.config.update(MAX_CONTENT_LENGTH=10*1024*1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
ROOT=Path(os.environ.get('APPLYTRACK_DATA','data')); ROOT.mkdir(exist_ok=True,parents=True)
FIELDS={'applications':['company','role','status','applied','url','notes','resume','followup'],'interviews':['company','role','day','time','notes'],'recruiters':['name','company','email','notes'],'resumes':['name','filename','stored']}
STATUS=['Applied','Shortlisted','Assessment','Interview','Offer','Rejected']
def db():
 c=sqlite3.connect(ROOT/'app.db'); c.row_factory=sqlite3.Row; return c
with db() as c:
 c.execute('CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,email TEXT UNIQUE,password TEXT)')
 for t,fs in FIELDS.items(): c.execute(f'CREATE TABLE IF NOT EXISTS {t}(id INTEGER PRIMARY KEY, owner INTEGER NOT NULL,'+','.join(f'{f} TEXT DEFAULT ""' for f in fs)+')')
 c.execute('CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY,owner INTEGER,message TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP)')
@app.before_request
def guard():
 if request.path.startswith('/api/') and request.path not in ['/api/login','/api/register'] and not session.get('uid'): return jsonify(error='Login required'),401
 if request.method not in ('GET','HEAD','OPTIONS') and request.path.startswith('/api/') and request.headers.get('X-ApplyTrack')!='1': return jsonify(error='Missing request header'),403
@app.get('/')
def home(): return render_template('index.html')
@app.post('/api/register')
@app.post('/api/login')
def auth():
 d=request.get_json(); email=str(d.get('email','')).strip().lower(); pw=str(d.get('password',''))
 if '@' not in email or len(pw)<8: return jsonify(error='Valid email and password of at least 8 characters required'),400
 with db() as c:
  if request.path.endswith('register'):
   try: c.execute('INSERT INTO users(email,password) VALUES(?,?)',(email,generate_password_hash(pw)))
   except sqlite3.IntegrityError: return jsonify(error='Account exists'),409
  u=c.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
  if not u or not check_password_hash(u['password'],pw): return jsonify(error='Invalid credentials'),401
  session.clear(); session['uid']=u['id']; return jsonify(email=email)
@app.post('/api/logout')
def logout(): session.clear(); return jsonify(ok=True)
@app.get('/api/me')
def me():
 with db() as c: return jsonify(email=c.execute('SELECT email FROM users WHERE id=?',(session['uid'],)).fetchone()[0])
def log(c,msg): c.execute('INSERT INTO activity(owner,message) VALUES(?,?)',(session['uid'],msg))
@app.route('/api/<table>',methods=['GET','POST'])
@app.route('/api/<table>/<int:id>',methods=['PUT','DELETE'])
def records(table,id=None):
 if table not in FIELDS or (table=='resumes' and request.method not in ['GET','DELETE']): return jsonify(error='Unsupported operation'),400
 fs=FIELDS[table]; uid=session['uid']
 with db() as c:
  if request.method=='GET': return jsonify([dict(r) for r in c.execute(f'SELECT * FROM {table} WHERE owner=? ORDER BY id DESC',(uid,))])
  if id is not None:
   old=c.execute(f'SELECT * FROM {table} WHERE owner=? AND id=?',(uid,id)).fetchone()
   if not old:return jsonify(error='Not found'),404
  if request.method=='DELETE':
   c.execute(f'DELETE FROM {table} WHERE owner=? AND id=?',(uid,id)); log(c,f'Deleted {table} record'); return jsonify(ok=True)
  d=request.get_json(); vals=[str(d.get(f,old[f] if id is not None else ''))[:4000] for f in fs]; v=dict(zip(fs,vals))
  if not vals[0].strip():return jsonify(error='Required field missing'),400
  if table=='applications':
   if not v['role'].strip() or v['status'] not in STATUS:return jsonify(error='Role and valid status required'),400
   if c.execute('SELECT id FROM applications WHERE owner=? AND lower(company)=lower(?) AND lower(role)=lower(?) AND id!=?',(uid,v['company'],v['role'],id or -1)).fetchone():return jsonify(error='Duplicate company and role'),409
  if request.method=='POST': c.execute(f'INSERT INTO {table}(owner,'+','.join(fs)+') VALUES('+','.join('?' for _ in range(len(fs)+1))+')',[uid]+vals)
  else:c.execute(f'UPDATE {table} SET '+','.join(f+'=?' for f in fs)+' WHERE owner=? AND id=?',vals+[uid,id])
  log(c,f'{request.method}: {table} · {vals[0]}'+(f' · {v["status"]}' if table=='applications' else '')); return jsonify(ok=True)
@app.get('/api/activity')
def activity():
 with db() as c:return jsonify([dict(r) for r in c.execute('SELECT message,created FROM activity WHERE owner=? ORDER BY id DESC LIMIT 50',(session['uid'],))])
@app.post('/api/upload')
def upload():
 f=request.files.get('file')
 if not f or not f.filename.lower().endswith('.pdf') or f.stream.read(5)!=b'%PDF-':return jsonify(error='PDF required'),400
 f.stream.seek(0); stored=uuid.uuid4().hex+'.pdf'; f.save(ROOT/stored)
 with db() as c:c.execute('INSERT INTO resumes(owner,name,filename,stored) VALUES(?,?,?,?)',(session['uid'],request.form.get('name') or f.filename,f.filename,stored))
 return jsonify(ok=True)
@app.get('/api/download/<int:id>')
def download(id):
 with db() as c:r=c.execute('SELECT * FROM resumes WHERE owner=? AND id=?',(session['uid'],id)).fetchone()
 if not r:return jsonify(error='Not found'),404
 return send_file((ROOT/r['stored']).resolve(),as_attachment=True,download_name=r['filename'])
@app.get('/api/export')
def export():
 with db() as c: rows=c.execute('SELECT '+','.join(FIELDS['applications'])+' FROM applications WHERE owner=?',(session['uid'],)).fetchall()
 s=io.StringIO(); w=csv.writer(s); w.writerow(FIELDS['applications']); w.writerows([["'"+v if v.startswith(('=','+','-','@')) else v for v in r] for r in rows]); return send_file(io.BytesIO(s.getvalue().encode()),mimetype='text/csv',as_attachment=True,download_name='applications.csv')
from gmail_sync import install
install(app,db,ROOT)
if __name__=='__main__':app.run(host='0.0.0.0',port=int(os.environ.get('PORT',8502)),debug=False)
