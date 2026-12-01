import os,tempfile
os.environ['APPLYTRACK_DATA']=tempfile.mkdtemp()
from app import app
H={'X-ApplyTrack':'1'}
def test_workflow():
 c=app.test_client(); assert c.get('/api/applications').status_code==401
 assert c.post('/api/register',json={'email':'test@example.com','password':'testpassword'},headers=H).status_code==200
 assert c.get('/api/applications').json==[]
 d={'company':'Test company','role':'Test role','status':'Applied'}
 assert c.post('/api/applications',json=d,headers=H).status_code==200
 assert c.post('/api/applications',json=d,headers=H).status_code==409
 i=c.get('/api/applications').json[0]['id']; assert c.put(f'/api/applications/{i}',json={'status':'Interview'},headers=H).status_code==200
 assert c.get('/api/applications').json[0]['status']=='Interview'
 c.post('/api/logout',headers=H); c.post('/api/register',json={'email':'other@example.com','password':'testpassword'},headers=H)
 assert c.get('/api/applications').json==[]
 assert c.delete(f'/api/applications/{i}',headers=H).status_code==404
