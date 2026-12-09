"""Local-only ModelGuard lab. Pure-Python synthetic-data logistic regression + protected demo API."""
from __future__ import annotations
import json, math, random, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
FEATURES = ["attendance", "practice", "prior_score", "sleep_hours"]
SEED = 42
rng = random.Random(SEED)

def sigmoid(z):
    z = max(-30.0, min(30.0, z))
    return 1.0 / (1.0 + math.exp(-z))

def make_rows(n, seed):
    r = random.Random(seed); rows=[]
    for _ in range(n):
        x=[r.random(), r.random(), r.random(), r.random()]
        logit=-3.0 + 1.7*x[0] + 1.9*x[1] + 2.8*x[2] + .35*x[3] + r.gauss(0,.48)
        rows.append((x, int(r.random() < sigmoid(logit))))
    return rows

def fit(rows, steps=1400, rate=.28, l2=.001):
    w=[0.0]*5; n=len(rows)
    for _ in range(steps):
        grad=[0.0]*5
        for x,y in rows:
            xx=[1.0]+x; err=sigmoid(sum(a*b for a,b in zip(w,xx)))-y
            for j,v in enumerate(xx): grad[j]+=err*v
        for j in range(5): w[j]=w[j]-rate*(grad[j]/n+l2*w[j])
    return w

def prob(w,x): return sigmoid(w[0]+sum(a*b for a,b in zip(w[1:],x)))

def predict(w,x): return int(prob(w,x)>=.5)

train=make_rows(900,SEED); holdout=make_rows(500,SEED+1); teacher=fit(train)
teacher_acc=sum(predict(teacher,x)==y for x,y in holdout)/len(holdout)
state={"run_id":None,"queries":0,"flags":0,"fidelity":None,"events":[],"policy":{"rate_limit":True,"pattern_detect":True,"confidence":False},"teacher_accuracy":teacher_acc,"model":"Synthetic student-outcome · Logistic Regression","trained_on":len(train)}

def reset():
    state.update(run_id=None,queries=0,flags=0,fidelity=None,events=[])

def run_attack(strategy,budget,subtype):
    # Every oracle answer comes from the locally trained teacher; only returned outputs train the substitute.
    budget=max(100,min(2000,int(budget))); strategy=strategy if strategy in ("random","adaptive","natural") else "random"
    r=random.Random(SEED + len(state["events"])*7 + budget); queried=[]; responses=[]; flagged=False
    limit_enabled=state["policy"]["rate_limit"]; detector=state["policy"]["pattern_detect"]
    allowed=min(budget,max(0,1000-state["queries"])) if limit_enabled else budget
    if allowed<=0: return {"error":"Session request cap reached. Reset the experiment or disable rate limiting."}
    adaptive_model=None
    for i in range(allowed):
        if strategy=="adaptive" and len(queried)>=30:
            # Fit only on observed API labels, then choose a candidate near the substitute's boundary.
            if i%30==0 or adaptive_model is None:
                adaptive_model=fit([(qx,qy) for qx,qy in queried],steps=100,rate=.25)
            candidates=[[r.random() for _ in FEATURES] for _ in range(24)]
            x=min(candidates,key=lambda candidate:abs(prob(adaptive_model,candidate)-.5))
        elif strategy=="natural":
            # Natural-like samples drawn from the same fictional feature population.
            x=[max(0,min(1,r.gauss(mu,sd))) for mu,sd in ((.68,.13),(.54,.20),(.48,.24),(.55,.16))]
        else: x=[r.random() for _ in FEATURES]
        p=prob(teacher,x); y=int(p>=.5)
        # Output minimization: labels are the only response visible to the substitute by default.
        visible_p=p if state["policy"]["confidence"] else None
        queried.append((x,y));responses.append((y,visible_p))
    # A separate substitute is trained only on API-returned labels.
    sub_rows=[(x,y) for (x,_),(y,_) in zip(queried,responses)]
    sub=fit(sub_rows,steps=800,rate=.25)
    fidelity=sum(predict(sub,x)==predict(teacher,x) for x,y in holdout)/len(holdout)
    diversity=sum(sum((x[j]-queried[max(0,i-1)][0][j])**2 for j in range(4))**.5 for i,(x,_) in enumerate(queried[1:],1))/max(1,len(queried)-1)
    signal={"random":.24,"adaptive":.66,"natural":.39}[strategy]
    if diversity<.16: signal+=.2
    flagged=bool(detector and signal>=.35)
    state["queries"]+=allowed; state["flags"]+=int(flagged); state["fidelity"]=round(fidelity*100,1)
    run_id=state["run_id"] or str(uuid.uuid4())[:8];state["run_id"]=run_id
    ev={"event":f"Run {len(state['events'])+1:02d} · {strategy.title()} extraction","strategy":strategy.title(),"volume":allowed,"fidelity":round(fidelity*100,1),"detection":"Unusual query pattern" if flagged else "Within baseline","status":"Flagged" if flagged else "Allowed","flagged":flagged,"run_id":run_id}
    state["events"].insert(0,ev);state["events"]=state["events"][:8]
    action="throttled by session quota" if allowed<budget else ("flagged by behaviour monitor" if flagged else "served under current policy")
    return {"run_id":run_id,"queries":allowed,"fidelity":round(fidelity*100,1),"teacher_accuracy":round(teacher_acc*100,1),"substitute_accuracy":round(sum(predict(sub,x)==y for x,y in holdout)/len(holdout)*100,1),"flagged":flagged,"action":action,"strategy":strategy,"confidence_returned":state["policy"]["confidence"],"feature_names":FEATURES,"disclaimer":"Real logistic-regression teacher and substitute trained locally on generated data; synthetic data is not student records."}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def send(self, code, obj, mime="application/json"):
        b=obj if isinstance(obj,bytes) else (json.dumps(obj).encode() if mime=="application/json" else obj.encode())
        self.send_response(code);self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(b)));self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(b)
    def do_GET(self):
        path=urlparse(self.path).path
        if path=="/api/state":
            self.send(200,{**state,"teacher_accuracy":round(teacher_acc*100,1),"feature_names":FEATURES,"trained_on":len(train),"holdout_size":len(holdout),"api":"local-only"});return
        if path=="/api/health": self.send(200,{"ok":True,"scope":"local-owned-model"});return
        target=(ROOT / ("index.html" if path=="/" else path.lstrip("/"))).resolve()
        if ROOT not in target.parents and target!=ROOT: self.send(403,{"error":"forbidden"});return
        if not target.exists() or not target.is_file(): self.send(404,{"error":"not found"});return
        mime="text/html; charset=utf-8" if target.suffix==".html" else "text/css; charset=utf-8" if target.suffix==".css" else "application/javascript; charset=utf-8" if target.suffix==".js" else "application/octet-stream"
        self.send(200,target.read_bytes(),mime)
    def do_POST(self):
        path=urlparse(self.path).path
        try: data=json.loads(self.rfile.read(int(self.headers.get("Content-Length",0)) or 0) or b"{}")
        except Exception: self.send(400,{"error":"invalid JSON"});return
        if path=="/api/run":
            out=run_attack(data.get("strategy"),data.get("budget",500),data.get("substitute","logistic regression"));self.send(429 if "error" in out else 200,out);return
        if path=="/api/policy":
            for k in ("rate_limit","pattern_detect","confidence"):
                if k in data: state["policy"][k]=bool(data[k])
            self.send(200,{"policy":state["policy"]});return
        if path=="/api/reset": reset();self.send(200,{"ok":True});return
        if path=="/api/predict":
            x=data.get("features")
            if not isinstance(x,list) or len(x)!=4 or any(not isinstance(v,(int,float)) or not 0<=v<=1 for v in x): self.send(422,{"error":"features must be four numeric values between 0 and 1"});return
            p=prob(teacher,x);out={"label":"Likely to perform well" if p>=.5 else "May need support","model":"student-outcome-logistic-regression"}
            if state["policy"]["confidence"]:out["confidence"]=round(p if p>=.5 else 1-p,4)
            self.send(200,out);return
        self.send(404,{"error":"not found"})

if __name__=="__main__":
    from os import environ
    host=environ.get("MODELguard_HOST","0.0.0.0");port=int(environ.get("PORT","8000"))
    print(f"ModelGuard local lab ready on {host}:{port}; synthetic logistic model trained. Health: /api/health",flush=True)
    ThreadingHTTPServer((host,port),Handler).serve_forever()
