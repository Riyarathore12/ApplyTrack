import os,re,json,threading,time
from datetime import datetime,timezone,timedelta
from email.utils import parseaddr
from pathlib import Path
SCOPE=['https://www.googleapis.com/auth/gmail.readonly']
START='2026/01/01'
LOCK=threading.Lock()
PORTALS={'linkedin':'LinkedIn','naukri':'Naukri','internshala':'Internshala','indeed':'Indeed','wellfound':'Wellfound','unstop':'Unstop','workday':'Workday','greenhouse':'Greenhouse','lever':'Lever'}
def classify(subject,body,sender,sent=False):
 text=subject+'\n'+body[:5000]; low=text.lower(); source=next((v for k,v in PORTALS.items() if k in sender.lower()),'Direct email')
 if re.search(r'job alert|recommended jobs|jobs you may|new jobs for you|job recommendations',subject,re.I):return None
 rules=[('Rejected',r'not moving forward|regret to inform|not selected|unsuccessful|not be proceeding'),('Offer',r'offer letter|pleased to offer you'),('Interview',r'interview invitation|interview is scheduled|schedule your interview|technical round|interview scheduled'),('Assessment',r'online assessment|coding assessment|assessment invitation|coding test'),('Shortlisted',r'shortlisted|selected for the next round'),('Applied',r'thank you for applying|application received|application submitted|applied for|received your application|application for|applying for')]
 status=next((s for s,p in rules if re.search(p,low)),None)
 if sent and status!='Applied':return None
 if not status:return None
 if re.search(r'\bipo\b|allotment advice|unblocking intimation|mutual fund|demat|stock market|investment opportunity', subject, re.I):return None
 if re.search(r'is hiring for|new work from home jobs|new jobs matching|recommended for you|jobs you might like|job digest|job alert|vacancies near you', subject, re.I):return None
 company=re.search(r'(?:company|organization)\s*:\s*([^\n\r]{2,100})',text,re.I)
 role=re.search(r'(?:job title|position|role)\s*:\s*([^\n\r]{2,100})',text,re.I)
 pair=re.search(r'(?:application for|applied for|applying for|application received for)\s+(.{2,100}?)\s+at\s+([^\n|.!]{2,80})',text,re.I)
 company_name = company.group(1).strip() if company else pair.group(2).strip() if pair else ''
 role_name = role.group(1).strip() if role else pair.group(1).strip() if pair else ''

 if not company_name or not role_name:
  match = re.search(r'(?:application for|applied for|application to)\s+(?:the\s+)?(.{2,100}?)\s+(?:at|with)\s+([^\n|.!]{2,80})', text, re.I)
  if match:
   role_name = role_name or match.group(1).strip()
   company_name = company_name or match.group(2).strip()

 if not company_name or not role_name:
  match = re.search(r'your application to\s+(.{2,80}?)\s+for\s+(.{2,100})', subject, re.I)
  if match:
   company_name = company_name or match.group(1).strip()
   role_name = role_name or match.group(2).strip()

 return {'company':company_name,'role':role_name,'status':status,'source':source}
def install(app,db,root):
 from flask import jsonify,request,session
 with db() as c:
  c.execute('CREATE TABLE IF NOT EXISTS gmail_accounts(owner INTEGER,email TEXT,token TEXT,last_sync TEXT DEFAULT "",error TEXT DEFAULT "",PRIMARY KEY(owner,email))')
  c.execute('CREATE TABLE IF NOT EXISTS gmail_events(id INTEGER PRIMARY KEY,owner INTEGER,account TEXT,mid TEXT,subject TEXT,sender TEXT,day TEXT,company TEXT,role TEXT,status TEXT,source TEXT,decision TEXT DEFAULT "review",UNIQUE(owner,account,mid))')
  c.execute('CREATE TABLE IF NOT EXISTS gmail_clock(owner INTEGER,application INTEGER,stamp TEXT,PRIMARY KEY(owner,application))')
 def service(token):
  from google.oauth2.credentials import Credentials
  from googleapiclient.discovery import build
  from google.auth.transport.requests import Request
  creds=Credentials.from_authorized_user_info(json.loads(token),SCOPE)
  if not creds.valid:creds.refresh(Request())
  return build('gmail','v1',credentials=creds,cache_discovery=False),creds
 def apply(c,uid,event,manual=False):
  company,role,status=event['company'].strip(),event['role'].strip(),event['status']
  if not company or not role:return False
  rows=c.execute('SELECT * FROM applications WHERE owner=? AND lower(trim(company))=lower(?) AND lower(trim(role))=lower(?)',(uid,company.lower(),role.lower())).fetchall()
  if len(rows)>1:return False
  if not rows:
   if status!='Applied' and not manual:return False
   aid=c.execute('INSERT INTO applications(owner,company,role,status,applied,notes) VALUES(?,?,?,?,?,?)',(uid,company,role,status,event['day'][:10] if status=='Applied' else '', 'Imported from '+event['source'])).lastrowid
  else:
   aid=rows[0]['id']; prev=c.execute('SELECT stamp FROM gmail_clock WHERE owner=? AND application=?',(uid,aid)).fetchone()
   if not manual and (status=='Applied' or (prev and prev[0]>event['day']) or rows[0]['status'] in ('Offer','Rejected')):return False
   c.execute('UPDATE applications SET status=? WHERE owner=? AND id=?',(status,uid,aid))
  c.execute('INSERT OR REPLACE INTO gmail_clock VALUES(?,?,?)',(uid,aid,event['day']))
  c.execute('INSERT INTO activity(owner,message) VALUES(?,?)',(uid,'Gmail: '+company+' · '+status))
  return True
 def sync(uid,email):
  import base64
  from email import policy
  from email.parser import BytesParser
  with db() as c: a=c.execute('SELECT * FROM gmail_accounts WHERE owner=? AND email=?',(uid,email)).fetchone()
  if not a:return
  try:
   svc,creds=service(a['token']); api=svc.users().messages(); query='after:2025/12/31 {"thank you for applying" "application received" "application submitted" "received your application" "your application" "interview invitation" "interview scheduled" "online assessment" "shortlisted" "offer letter" "joining letter" "not moving forward" "regret to inform" "applying for" "application for"} -subject:IPO -subject:"job alert" -subject:"recommended jobs" -subject:"is hiring for"'; page=None; ids=[]
   while True:
    result=api.list(userId='me',q=query,pageToken=page,maxResults=50).execute(num_retries=5);ids.extend(x['id'] for x in result.get('messages',[]));page=result.get('nextPageToken')
    if not page:break
   for mid in reversed(ids):
    with db() as c:
     if c.execute('SELECT 1 FROM gmail_events WHERE owner=? AND account=? AND mid=?',(uid,email,mid)).fetchone():continue
    time.sleep(0.5)
    raw=api.get(userId='me',id=mid,format='raw').execute(num_retries=5); msg=BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw['raw']+'===')); subject=str(msg.get('Subject',''));sender=str(msg.get('From','')); part=msg.get_body(preferencelist=('plain','html'));body=part.get_content() if part else ''; body=re.sub('<[^>]+>',' ',body) if part and part.get_content_type()=='text/html' else body
    day=datetime.fromtimestamp(int(raw['internalDate'])/1000,timezone.utc).isoformat(); found=classify(subject,body,sender,'SENT' in raw.get('labelIds',[]))
    with db() as c:
     if not c.execute('SELECT 1 FROM gmail_accounts WHERE owner=? AND email=?',(uid,email)).fetchone():return
     if not found:found={'company':'','role':'','status':'','source':''};decision='ignored'
     else:decision='imported' if apply(c,uid,{**found,'day':day}) else 'review'
     c.execute('INSERT OR IGNORE INTO gmail_events(owner,account,mid,subject,sender,day,company,role,status,source,decision) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(uid,email,mid,subject[:500] if decision!='ignored' else '',sender[:500] if decision!='ignored' else '',day,found['company'],found['role'],found['status'],found['source'],decision))
   with db() as c:c.execute('UPDATE gmail_accounts SET token=?,last_sync=?,error="" WHERE owner=? AND email=?',(creds.to_json(),datetime.now(timezone.utc).isoformat(),uid,email))
  except Exception as e:
   with db() as c:c.execute('UPDATE gmail_accounts SET error=? WHERE owner=? AND email=?',(type(e).__name__ + ' — HTTP ' + str(getattr(getattr(e, 'resp', None), 'status', 'unknown')) + ' — ' + str(getattr(e, 'reason', 'Unknown reason')),uid,email))
 def worker():
  if not LOCK.acquire(False):return
  try:
   with db() as c: accounts=c.execute('SELECT owner,email FROM gmail_accounts').fetchall()
   for a in accounts:sync(a['owner'],a['email'])
  finally:LOCK.release()
 @app.get('/api/gmail/accounts')
 def accounts():
  with db() as c:return jsonify([dict(r) for r in c.execute('SELECT email,last_sync,error FROM gmail_accounts WHERE owner=?',(session['uid'],))])
 @app.post('/api/gmail/connect')
 def connect():
  try:
   token=request.get_json()['token']; svc,creds=service(token);email=svc.users().getProfile(userId='me').execute(num_retries=5)['emailAddress']
   with db() as c:c.execute('INSERT INTO gmail_accounts(owner,email,token) VALUES(?,?,?) ON CONFLICT(owner,email) DO UPDATE SET token=excluded.token',(session['uid'],email,creds.to_json()))
   return jsonify(email=email)
  except Exception:return jsonify(error='Could not validate Gmail OAuth credentials'),400
 @app.post('/api/gmail/sync')
 def trigger():
  threading.Thread(target=worker,daemon=True).start();return jsonify(ok=True)
 @app.post('/api/gmail/disconnect')
 def disconnect():
  with db() as c:c.execute('DELETE FROM gmail_accounts WHERE owner=? AND email=?',(session['uid'],request.get_json()['email']))
  return jsonify(ok=True)
 @app.get('/api/gmail/review')
 def review():
  with db() as c:return jsonify([dict(r) for r in c.execute('SELECT * FROM gmail_events WHERE owner=? AND decision="review" ORDER BY day DESC LIMIT 500',(session['uid'],))])
 @app.post('/api/gmail/review/<int:id>')
 def resolve(id):
  d=request.get_json();uid=session['uid']
  with db() as c:
   r=c.execute('SELECT * FROM gmail_events WHERE owner=? AND id=? AND decision="review"',(uid,id)).fetchone()
   if not r:return jsonify(error='Not found'),404
   if d.get('ignore'):decision='ignored'
   else:
    event={**dict(r),'company':str(d.get('company',''))[:150],'role':str(d.get('role',''))[:150],'status':d.get('status')}
    if event['status'] not in ['Applied','Shortlisted','Assessment','Interview','Offer','Rejected'] or not apply(c,uid,event,True):return jsonify(error='Company, role and valid status required'),400
    decision='imported'
   c.execute('UPDATE gmail_events SET decision=? WHERE id=?',(decision,id))
  return jsonify(ok=True)
 def loop():
  while True:time.sleep(300);worker()
 if os.environ.get('APPLYTRACK_SYNC')=='1':threading.Thread(target=loop,daemon=True).start()
