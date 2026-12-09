"""Local-only ModelGuard lab. Pure-Python synthetic-data logistic regression + protected demo API."""
from __future__ import annotations
import json, math, random, time, uuid, hashlib, os, hmac, http.client, secrets, threading, ipaddress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, urlsplit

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

# Safe model interchange: coefficients only, never executable pickle/joblib artifacts.
INSTANCE_DIR=ROOT/"instance"
MODEL_FILE=INSTANCE_DIR/"deployed_model.json"
MODEL_MAX_BYTES=1_000_000
MAX_REQUEST_BYTES=max(10_000,min(20_000_000,int(os.environ.get("MODELGUARD_MAX_REQUEST_BYTES","5000000"))))
MAX_RESPONSE_BYTES=max(10_000,min(50_000_000,int(os.environ.get("MODELGUARD_MAX_RESPONSE_BYTES","20000000"))))
API_KEY=os.environ.get("MODELGUARD_API_KEY","")
SERVER_PORT=int(os.environ.get("PORT","8000"))
if not 1<=SERVER_PORT<=65535: raise ValueError("PORT must be between 1 and 65535")
UPSTREAM_RAW=os.environ.get("MODELGUARD_UPSTREAM_URL","").strip()
UPSTREAM_IS_MOCK=not UPSTREAM_RAW
UPSTREAM_URL=UPSTREAM_RAW or f"http://127.0.0.1:{SERVER_PORT}/api/mock-upstream"
UPSTREAM_PARTS=urlsplit(UPSTREAM_URL)
if UPSTREAM_PARTS.scheme not in ("http","https") or not UPSTREAM_PARTS.hostname or UPSTREAM_PARTS.username or UPSTREAM_PARTS.password or UPSTREAM_PARTS.fragment:
    raise ValueError("MODELGUARD_UPSTREAM_URL must be an HTTP(S) URL without credentials or fragment")
ALLOWED_UPSTREAM_HOSTS={h.strip().lower() for h in os.environ.get("MODELGUARD_UPSTREAM_HOSTS","127.0.0.1,localhost,::1").split(",") if h.strip()}
if UPSTREAM_PARTS.hostname.lower() not in ALLOWED_UPSTREAM_HOSTS:
    raise ValueError("Configured upstream host is not in MODELGUARD_UPSTREAM_HOSTS; only owner-authorized upstream hosts may be used")
try:UPSTREAM_IS_LOOPBACK=ipaddress.ip_address(UPSTREAM_PARTS.hostname).is_loopback
except ValueError:UPSTREAM_IS_LOOPBACK=UPSTREAM_PARTS.hostname.lower() in ("localhost",)
if UPSTREAM_PARTS.scheme=="http" and not UPSTREAM_IS_LOOPBACK:raise ValueError("Non-loopback upstream APIs must use HTTPS")
UPSTREAM_TIMEOUT=float(os.environ.get("MODELGUARD_UPSTREAM_TIMEOUT","10"))
if not 1<=UPSTREAM_TIMEOUT<=120: raise ValueError("MODELGUARD_UPSTREAM_TIMEOUT must be from 1 to 120 seconds")
UPSTREAM_TOKEN=os.environ.get("MODELGUARD_UPSTREAM_TOKEN","")
MOCK_UPSTREAM_SECRET=secrets.token_urlsafe(32)

def validate_model(spec):
    if not isinstance(spec,dict) or spec.get("format")!="modelguard.linear.v1":
        raise ValueError("Unsupported model file. Expected the ModelGuard linear.v1 JSON format; pickle/joblib uploads are intentionally rejected.")
    task=spec.get("task")
    if task not in ("regression","binary_classification"):
        raise ValueError("task must be regression or binary_classification")
    names=spec.get("feature_names");weights=spec.get("coefficients")
    if not isinstance(names,list) or not names or len(names)>128 or any(not isinstance(n,str) or not n.strip() or len(n)>64 for n in names) or len(set(names))!=len(names):
        raise ValueError("feature_names must contain 1–128 unique, non-empty names")
    if not isinstance(weights,list) or len(weights)!=len(names): raise ValueError("coefficients must have one number per feature")
    intercept=spec.get("intercept",0.0)
    means=spec.get("feature_means",[0.0]*len(names));scales=spec.get("feature_scales",[1.0]*len(names))
    vectors=[weights,means,scales]
    if any(not isinstance(vec,list) or len(vec)!=len(names) for vec in vectors): raise ValueError("coefficients, feature_means, and feature_scales must match feature count")
    values=[intercept]+[v for vec in vectors for v in vec]
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or abs(v)>1e12 for v in values): raise ValueError("model numeric values must be finite and within +/-1e12")
    if any(v<=0 for v in scales): raise ValueError("feature_scales must be positive")
    name=spec.get("name","Uploaded linear model")
    if not isinstance(name,str) or not name.strip() or len(name)>120: raise ValueError("name must be a non-empty string up to 120 characters")
    output=spec.get("output_name","prediction")
    if not isinstance(output,str) or not output.strip() or len(output)>64: raise ValueError("output_name must be a non-empty string up to 64 characters")
    example=spec.get("example_input",means)
    if not isinstance(example,list) or len(example)!=len(names) or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in example):raise ValueError("example_input must contain one finite number per feature")
    clean={"format":"modelguard.linear.v1","name":name.strip(),"task":task,"output_name":output.strip(),"feature_names":names,"coefficients":[float(v) for v in weights],"intercept":float(intercept),"feature_means":[float(v) for v in means],"feature_scales":[float(v) for v in scales],"example_input":[float(v) for v in example]}
    clean["model_id"]=hashlib.sha256(json.dumps(clean,sort_keys=True,separators=(",",":")).encode()).hexdigest()[:12]
    return clean

def evaluate_uploaded(spec,values):
    if not isinstance(values,list) or len(values)!=len(spec["feature_names"]): raise ValueError(f"features must contain exactly {len(spec['feature_names'])} values in the model's declared feature order")
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in values): raise ValueError("feature values must be finite numbers")
    scaled=[(float(v)-m)/s for v,m,s in zip(values,spec["feature_means"],spec["feature_scales"])]
    raw=spec["intercept"]+sum(w*x for w,x in zip(spec["coefficients"],scaled))
    if spec["task"]=="binary_classification":
        score=sigmoid(raw)
        return {"prediction":int(score>=.5),"score":score}
    return {"prediction":raw}

def model_summary(spec):
    return {**{k:spec[k] for k in ("format","name","task","output_name","feature_names","model_id")},"input_defaults":spec.get("example_input",spec.get("feature_means",[0.0]*len(spec["feature_names"]))) }

protected_lock=threading.Lock()
def rate_check(client):
    now=time.monotonic()
    with protected_lock:
        entry=protected_windows.get(client)
        if not entry or now-entry["started"]>=60:
            entry={"started":now,"count":0};protected_windows[client]=entry
        if state["policy"]["rate_limit"] and entry["count"]>=protected_rpm:
            protected_stats["blocked"]+=1
            return False
        entry["count"]+=1;protected_stats["requests"]+=1
        if len(protected_windows)>2048:
            for key,value in list(protected_windows.items()):
                if now-value["started"]>=60:protected_windows.pop(key,None)
        return True

def upstream_request(raw_body, internal_mock=False):
    """Forward a JSON request to an explicitly allow-listed owner-controlled model API."""
    parts=UPSTREAM_PARTS;port=parts.port or (443 if parts.scheme=="https" else 80)
    target=(parts.path or "/")+(f"?{parts.query}" if parts.query else "")
    headers={"Content-Type":"application/json","Accept":"application/json","Content-Length":str(len(raw_body))}
    if UPSTREAM_TOKEN:headers["Authorization"]=f"Bearer {UPSTREAM_TOKEN}"
    if internal_mock:headers["X-ModelGuard-Internal"]=MOCK_UPSTREAM_SECRET
    conn=(http.client.HTTPSConnection(parts.hostname,port,timeout=UPSTREAM_TIMEOUT) if parts.scheme=="https" else http.client.HTTPConnection(parts.hostname,port,timeout=UPSTREAM_TIMEOUT))
    started=time.perf_counter()
    try:
        conn.request("POST",target,body=raw_body,headers=headers)
        response=conn.getresponse()
        if response.status in (301,302,303,307,308):
            response.read(4096);return 502,{"Content-Type":"application/json"},json.dumps({"error":"Upstream redirects are disabled by the gateway"}).encode(),(time.perf_counter()-started)*1000
        if response.length is not None and response.length>MAX_RESPONSE_BYTES:
            response.read(4096);return 502,{"Content-Type":"application/json"},json.dumps({"error":"Upstream response exceeds configured gateway size limit"}).encode(),(time.perf_counter()-started)*1000
        body=response.read(MAX_RESPONSE_BYTES+1)
        if len(body)>MAX_RESPONSE_BYTES:return 502,{"Content-Type":"application/json"},json.dumps({"error":"Upstream response exceeds configured gateway size limit"}).encode(),(time.perf_counter()-started)*1000
        out_headers={"Content-Type":response.getheader("Content-Type","application/json")}
        retry_after=response.getheader("Retry-After")
        if retry_after and retry_after.isdigit():out_headers["Retry-After"]=retry_after
        return response.status,out_headers,body,(time.perf_counter()-started)*1000
    finally:conn.close()

train=make_rows(900,SEED); holdout=make_rows(500,SEED+1); teacher=fit(train)
default_model={"format":"modelguard.local.teacher.v1","name":"Synthetic student-outcome · Logistic Regression","task":"binary_classification","output_name":"prediction","feature_names":FEATURES,"coefficients":teacher[1:],"intercept":teacher[0],"feature_means":[0.0]*len(FEATURES),"feature_scales":[1.0]*len(FEATURES),"example_input":[0.5]*len(FEATURES),"model_id":"local-teacher"}
active_model=default_model
if MODEL_FILE.exists():
    try: active_model=validate_model(json.loads(MODEL_FILE.read_text()))
    except Exception: active_model=default_model
protected_stats={"requests":0,"blocked":0,"alerts":0,"last_request":None}
protected_rpm=max(1,min(600,int(os.environ.get("MODELGUARD_RPM","120"))))
protected_windows={}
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
    def send(self, code, obj, mime="application/json", extra_headers=None):
        b=obj if isinstance(obj,bytes) else (json.dumps(obj).encode() if mime=="application/json" else obj.encode())
        self.send_response(code);self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(b)));self.send_header("Cache-Control","no-store")
        for key,value in (extra_headers or {}).items():self.send_header(key,value)
        self.end_headers();self.wfile.write(b)
    def do_GET(self):
        path=urlparse(self.path).path
        if path=="/api/state":
            self.send(200,{**state,"teacher_accuracy":round(teacher_acc*100,1),"feature_names":FEATURES,"trained_on":len(train),"holdout_size":len(holdout),"api":"local-only"});return
        if path=="/api/model":
            self.send(200,{"model":model_summary(active_model),"is_uploaded":active_model is not default_model,"protection":{"rate_limit_enabled":state["policy"]["rate_limit"],"requests_per_minute":protected_rpm,"pass_through":True,"auth_required":bool(API_KEY),"stats":protected_stats}});return
        if path=="/api/gateway/status":
            self.send(200,{"enabled":True,"upstream_mode":"local mock model API" if UPSTREAM_IS_MOCK else "owner-configured allow-listed API","pass_through":True,"auth_required":bool(API_KEY),"rate_limit_rpm":protected_rpm,"request_limit_bytes":MAX_REQUEST_BYTES,"response_limit_bytes":MAX_RESPONSE_BYTES,"streaming":False});return
        if path=="/api/health": self.send(200,{"ok":True,"scope":"local-owned-model"});return
        target=(ROOT / ("index.html" if path=="/" else path.lstrip("/"))).resolve()
        if ROOT not in target.parents and target!=ROOT: self.send(403,{"error":"forbidden"});return
        if not target.exists() or not target.is_file(): self.send(404,{"error":"not found"});return
        mime="text/html; charset=utf-8" if target.suffix==".html" else "text/css; charset=utf-8" if target.suffix==".css" else "application/javascript; charset=utf-8" if target.suffix==".js" else "application/octet-stream"
        self.send(200,target.read_bytes(),mime)
    def do_POST(self):
        global active_model
        path=urlparse(self.path).path
        try:
            length=int(self.headers.get("Content-Length",0))
            allowed_size=MAX_REQUEST_BYTES if path=="/gateway/predict" else MODEL_MAX_BYTES
            if length<0 or length>allowed_size:self.send(413,{"error":f"Request exceeds configured {allowed_size}-byte limit"});return
            raw_body=self.rfile.read(length)
            data=json.loads(raw_body or b"{}")
        except Exception: self.send(400,{"error":"invalid JSON"});return
        if API_KEY and path in ("/api/model/upload","/api/model/reset","/api/predict","/gateway/predict"):
            supplied=self.headers.get("Authorization","")
            supplied=supplied[7:] if supplied.startswith("Bearer ") else ""
            if not hmac.compare_digest(supplied,API_KEY):self.send(401,{"error":"valid ModelGuard bearer key required"});return
        if path=="/api/model/reset":
            try:
                if MODEL_FILE.exists():MODEL_FILE.unlink()
                active_model=default_model
                self.send(200,{"ok":True,"model":model_summary(active_model)})
            except OSError as exc:self.send(500,{"error":str(exc)})
            return
        if path=="/api/model/upload":
            try:
                uploaded=validate_model(data)
                INSTANCE_DIR.mkdir(parents=True,exist_ok=True)
                temp_file=MODEL_FILE.with_suffix(".tmp")
                temp_file.write_text(json.dumps(uploaded,indent=2)+chr(10),encoding="utf-8")
                os.replace(temp_file,MODEL_FILE)
                active_model=uploaded
                self.send(200,{"ok":True,"model":model_summary(active_model),"is_uploaded":True})
            except (ValueError,OSError) as exc:self.send(422,{"error":str(exc)})
            return
        if path=="/api/mock-upstream":
            supplied=self.headers.get("X-ModelGuard-Internal","")
            if not UPSTREAM_IS_MOCK or not hmac.compare_digest(supplied,MOCK_UPSTREAM_SECRET):self.send(403,{"error":"not a public model endpoint"});return
            features=data.get("features") if isinstance(data,dict) else None
            try:
                if active_model is default_model:
                    if not isinstance(features,list) or len(features)!=len(FEATURES) or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=1 for v in features):raise ValueError("features must be four finite values in [0, 1]")
                    p=prob(teacher,features);upstream_output={"label":"Likely to perform well" if p>=.5 else "May need support"}
                else:upstream_output=evaluate_uploaded(active_model,features)
            except ValueError as exc:self.send(422,{"error":str(exc)});return
            self.send(200,upstream_output);return
        if path=="/gateway/predict":
            if not isinstance(data,dict):self.send(422,{"error":"gateway request body must be a JSON object"});return
            client=self.client_address[0] if self.client_address else "local-client"
            request_id=str(uuid.uuid4())[:12]
            if not rate_check(client):
                self.send(429,{"error":"ModelGuard request limit reached; no upstream request was sent","request_id":request_id,"policy_action":"throttled"},extra_headers={"Retry-After":"60","X-ModelGuard-Request-ID":request_id,"X-ModelGuard-Policy":"throttled"});return
            started=time.perf_counter()
            try:status,headers,body,upstream_ms=upstream_request(raw_body,internal_mock=UPSTREAM_IS_MOCK)
            except (OSError,http.client.HTTPException,TimeoutError) as exc:
                protected_stats["alerts"]+=1
                self.send(502,{"error":"Configured model upstream is unavailable","request_id":request_id,"policy_action":"upstream_error"},extra_headers={"X-ModelGuard-Request-ID":request_id});return
            latency=round((time.perf_counter()-started)*1000,3)
            with protected_lock:
                protected_stats["last_request"]={"request_id":request_id,"latency_ms":latency,"upstream_latency_ms":round(upstream_ms,3),"status":status,"policy_action":"pass_through" if 200<=status<300 else "upstream_status","client":client}
            extra={"X-ModelGuard-Request-ID":request_id,"X-ModelGuard-Policy":"pass-through"}
            self.send(status,body,headers.get("Content-Type","application/json"),extra_headers=extra);return
        if path=="/api/run":
            out=run_attack(data.get("strategy"),data.get("budget",500),data.get("substitute","logistic regression"));self.send(429 if "error" in out else 200,out);return
        if path=="/api/policy":
            for k in ("rate_limit","pattern_detect","confidence"):
                if k in data: state["policy"][k]=bool(data[k])
            self.send(200,{"policy":state["policy"]});return
        if path=="/api/reset": reset();self.send(200,{"ok":True});return
        if path=="/api/predict":
            client=self.client_address[0] if self.client_address else "local-client"
            request_id=str(uuid.uuid4())[:12]
            if not rate_check(client):
                self.send(429,{"error":"Protected model API rate limit reached. The model output has not been altered.","request_id":request_id,"policy_action":"throttled"});return
            started=time.perf_counter();x=data.get("features")
            try:
                if active_model is default_model:
                    if not isinstance(x,list) or len(x)!=4 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not 0<=v<=1 for v in x):raise ValueError("features must be four numeric values between 0 and 1")
                    p=prob(teacher,x);out={"label":"Likely to perform well" if p>=.5 else "May need support","model":"student-outcome-logistic-regression"}
                    if state["policy"]["confidence"]:out["confidence"]=round(p if p>=.5 else 1-p,4)
                else:
                    prediction=evaluate_uploaded(active_model,x)
                    # Pass-through policy: preserve the uploaded model's raw inference result.
                    out={**prediction,"model":active_model["name"],"model_id":active_model["model_id"],"output_name":active_model["output_name"]}
            except ValueError as exc:self.send(422,{"error":str(exc),"request_id":request_id});return
            latency=round((time.perf_counter()-started)*1000,3)
            protected_stats["last_request"]={"request_id":request_id,"latency_ms":latency,"policy_action":"pass_through","model_id":active_model["model_id"]}
            out.update({"request_id":request_id,"policy_action":"pass_through","latency_ms":latency})
            self.send(200,out);return
        self.send(404,{"error":"not found"})

if __name__=="__main__":
    from os import environ
    host=environ.get("MODELGUARD_HOST","0.0.0.0");port=SERVER_PORT
    print(f"ModelGuard local lab ready on {host}:{port}; synthetic logistic model trained. Health: /api/health",flush=True)
    ThreadingHTTPServer((host,port),Handler).serve_forever()
