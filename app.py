import json, os, signal, subprocess as sp, threading, time, uuid
from pathlib import Path
from urllib.request import Request, urlopen
import pgserver, psycopg
from flask import Flask, request, abort

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 200000
root = Path(os.getenv('DATA','artifacts')).resolve()
root.mkdir(mode=0o700, exist_ok=True)
pg = pgserver.get_server(root/'postgres')
db = psycopg.connect(pg.get_uri(), autocommit=True)
db.execute("create table if not exists workspace(id int primary key, body jsonb)")
row = db.execute("select body from workspace where id=1").fetchone()
state = row[0] if row else dict(tasks=[], chat=[])
lock = threading.RLock()
workers = json.loads(os.getenv('WORKERS','{}'))
repo = os.getenv('REPO')
tests = json.loads(os.getenv('TESTS','[]'))
limit = int(os.getenv('ATTEMPTS','2'))
budget = int(os.getenv('RUN_BUDGET','30'))
port = int(os.getenv('PORT','8181'))
bridge = os.getenv('BRIDGE','http://127.0.0.1:8182')

def save(message):
    state['chat'].append([time.strftime('%F %T'),message])
    db.execute("insert into workspace values(1,%s) on conflict(id) do update set body=excluded.body",(json.dumps(state),))

def git(path,*args):
    return sp.check_output(['git','-C',str(path),*args],stderr=sp.STDOUT,text=True).strip()

def plan(text,owner):
    parts = [x.strip() for x in text.replace(' and ',',').replace('\n',',').split(',') if x.strip()]
    if not 1 <= len(parts) <= 24: abort(400,'Enter 1–24 work items')
    project = uuid.uuid4().hex[:12]
    def add(title,deps,role):
        ident = uuid.uuid4().hex[:12]
        state['tasks'].append(dict(id=ident,project=project,title=title,goal=text,owner=owner,
            deps=deps,role=role,status='draft',attempts=0,evidence=[]))
        return ident
    first = add('Define shared contracts',[ ],'codex')
    items = [add(x,[first],'agy' if any(w in x.lower() for w in ('dashboard','ui','frontend')) else
                 'claude' if 'assistant' in x.lower() else 'codex') for x in parts]
    check = add('Verify integration',items,'test')
    review = add('Independent review',[check],'review')
    add('Approve release',[review],'owner')
    return project

@app.before_request
def local():
    if request.host != f'127.0.0.1:{port}' or (request.method=='POST' and
        (not request.is_json or request.headers.get('Origin',request.host_url.rstrip('/')) != request.host_url.rstrip('/'))):
        abort(403)

@app.get('/')
def index():
    return app.send_static_file('index.html')

@app.get('/state')
def snapshot():
    with lock:
        return dict(**state,workers=list(workers),ready=bool(repo and tests and workers))

@app.post('/action')
def action():
    data = request.json
    op = data['op']
    name = data.get('name','').strip() or 'Owner'
    text = data.get('text','').strip()
    with lock:
        if op=='plan':
            key = plan(text,name)
            save(f'{name} proposed {key} · {text}')
            return dict(id=key)
        if op=='chat' and text:
            save(f'{name} · {text}')
            return {}
        t = next((x for x in state['tasks'] if x['id']==data.get('id')),None)
        if not t: abort(404)
        group = [x for x in state['tasks'] if x['project']==t['project']]
        status = t['status']
        if op=='start' and status=='draft':
            if not (repo and workers and tests): abort(409,'Configure REPO, WORKERS and TESTS first')
            branch = 'team/'+t['project']
            git(repo,'branch',branch,'HEAD')
            for x in group: x.update(status='queued',branch=branch)
        elif op=='cancel' and status in ('running','queued'):
            t['status']='stopping' if status=='running' else 'paused'
        elif op=='resume' and status in ('paused','failed') and t['attempts']<limit:
            t['status']='queued'
        elif op=='approve' and status=='waiting' and text:
            if t['role']=='owner' and name!=t['owner']: abort(403)
            if t['role']=='review' and name.casefold()==t['owner'].casefold(): abort(403,'Use an independent reviewer')
            t['evidence'].append(text)
            t['status']='done'
        elif op=='bridge':
            body=dict(task_id=t['id'],source=t['role'],context=json.dumps(t))
            with urlopen(Request(bridge+'/reviews',json.dumps(body).encode(),
                                 {'Content-Type':'application/json'}),timeout=4) as response:
                t['review']=json.load(response)['id']
        elif op=='import' and t.get('review'):
            with urlopen(bridge+'/reviews/'+t['review'],timeout=4) as response:
                feedback=json.load(response)
            if feedback['status']!='approved' or t.get('imported')==t['review']: abort(409)
            text=feedback['response']
            plan('\n'.join(feedback.get('recommendations',[text])),t['owner'])
            t['imported']=t['review']
        else: abort(409,'Invalid transition or exhausted attempt limit')
        save(f"{name} · {op} {t['id']} {text}")
        return {}

def run(t,cmd,path,prompt,label):
    log=root/f"{t['id']}-{t['attempts']}-{label}.log"
    with log.open('wb') as out:
        proc=sp.Popen(cmd,cwd=path,stdin=sp.PIPE,stdout=out,stderr=sp.STDOUT,start_new_session=True)
        deadline=time.monotonic()+int(os.getenv('TIMEOUT','600'))
        try:
            while True:
                try:
                    proc.communicate(prompt.encode() if prompt is not None else None,timeout=.4)
                    break
                except sp.TimeoutExpired:
                    prompt=None
                    if time.monotonic()>deadline or t['status']=='stopping':
                        raise RuntimeError('Cancelled or timed out')
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGKILL)
                proc.wait()
    with log.open('rb') as f:
        f.seek(max(0,log.stat().st_size-3000))
        tail=f.read().decode(errors='replace')
    with lock: t['evidence'].append(f'{label} exit {proc.returncode}\n{tail}')
    if proc.returncode: raise RuntimeError(label+' failed')

def execute(t):
    path=root/t['id']
    if not path.exists():
        git(repo,'worktree','add','--detach',str(path),t['branch'])
    if t['role']!='test':
        run(t,workers[t['agent']],path,json.dumps(dict(task=t,history=state['chat'][-20:])),'worker')
    run(t,tests,path,'','tests')
    with lock:
        if t['status']=='stopping': raise RuntimeError('Cancelled')
        if t['role']!='test':
            git(path,'add','-A')
            if git(path,'diff','--cached','--name-only'):
                git(path,'-c','user.name=AgentTeam','-c','user.email=team@localhost','commit','-m',t['id'])
            if git(path,'rev-parse','HEAD')==git(repo,'rev-parse',t['branch']):
                raise RuntimeError('No implementation changes')
            git(path,'update-ref','refs/heads/'+t['branch'],git(path,'rev-parse','HEAD'),t['base'])
        t['commit']=git(path,'rev-parse','HEAD')
        t['status']='done'
        save(t['id']+' verified '+t['commit'])

def schedule():
    while True:
        time.sleep(.5)
        with lock:
            tasks=state['tasks']
            done={x['id'] for x in tasks if x['status']=='done'}
            t=next((x for x in tasks if x['status']=='queued' and set(x['deps'])<=done
                    and not any(y['project']==x['project'] and y['status'] in ('failed','paused') for y in tasks)),None)
            if not t: continue
            if t['role'] in ('review','owner'):
                t['status']='waiting'
                save(t['id']+' awaiting '+t['role'])
                continue
            if sum(x['attempts'] for x in tasks if x['project']==t['project'])>=budget:
                t['status']='failed'
                save(t['id']+' budget exhausted')
                continue
            t.update(status='running',attempts=t['attempts']+1,agent=t['role'] if t['role'] in workers else next(iter(workers)))
            save(t['id']+' running '+t['role'])
        try:
            t.setdefault('base',git(repo,'rev-parse',t['branch']))
            execute(t)
        except Exception as exc:
            with lock:
                t['status']='paused' if t['status']=='stopping' else 'queued' if t['attempts']<limit else 'failed'
                t['evidence'].append(str(exc))
                save(t['id']+' '+t['status']+' '+str(exc))

if __name__=='__main__':
    from waitress import serve
    for task in state['tasks']:
        if task['status'] in ('running','stopping'):
            task['status']='paused'
            save(task['id']+' interrupted')
    threading.Thread(target=schedule,daemon=True).start()
    serve(app,host='127.0.0.1',port=port)
