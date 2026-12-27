"""Exercise the scheduler with a real temporary repo, no provider credentials."""
import json,os,subprocess,sys,tempfile,time,threading
from pathlib import Path

tmp=tempfile.TemporaryDirectory()
repo=Path(tmp.name)/'repo'
def git(*args):
    return subprocess.check_output(['git','-C',str(repo),*args],text=True).strip()
repo.mkdir()
git('init','-q','-b','main')
git('-c','user.name=test','-c','user.email=test@example.org','commit','--allow-empty','-m','init')
worker=[sys.executable,'-c',"""
import json,sys,pathlib
t=json.load(sys.stdin)['task']
pathlib.Path(t['id']).write_text('fail' if t['attempts']==1 else 'pass')
"""]
tests=[sys.executable,'-c',"""
from pathlib import Path
assert all(f.read_text()=='pass' for f in Path('.').glob('????????????'))
"""]
os.environ.update(DATA=tmp.name,REPO=str(repo),WORKERS=json.dumps(dict(codex=worker,agy=worker,claude=worker)),
                  TESTS=json.dumps(tests),PORT='8181',RUN_BUDGET='20',ATTEMPTS='2')
import app
client=app.app.test_client()
def post(op,code=200,**data):
    r=client.post('/action',json=dict(op=op,**data),base_url='http://127.0.0.1:8181')
    assert r.status_code==code,r.data
def wait(t):
    for _ in range(200):
        if t['status']=='waiting': return
        time.sleep(.15)
    raise AssertionError(app.state)
post('plan',text='login, dashboard and assistant')
tasks=app.state['tasks']
post('start',id=tasks[0]['id'])
post('cancel',id=tasks[0]['id'])
post('resume',id=tasks[0]['id'])
threading.Thread(target=app.schedule,daemon=True).start()
wait(tasks[-2])
assert all(t['attempts']==2 for t in tasks[:4])
assert git('rev-list','--count','main..'+tasks[0]['branch'])=='4'
post('approve',403,id=tasks[-2]['id'],text='ok')
post('approve',id=tasks[-2]['id'],text='checked',name='Reviewer')
wait(tasks[-1])
post('approve',id=tasks[-1]['id'],text='accepted')
assert all(t['status']=='done' for t in tasks)
print('Scheduler passed')
if os.getenv('TEST_BRIDGE'):
    from urllib.request import Request,urlopen
    t=tasks[0]
    post('bridge',id=t['id'])
    url=app.bridge+'/reviews/'+t['review']
    for op in ['import','approve']:
        if op=='approve': post('import',409,id=t['id'])
        urlopen(Request(url,json.dumps(dict(op=op,response='Add coverage')).encode(),{'Content-Type':'application/json'})).close()
    post('import',id=t['id'])
    post('import',409,id=t['id'])
    assert tasks[-1]['status']=='draft'
    print('Review integration passed')
