import os,json,threading,secrets,hmac,time,re,datetime as dt
from pathlib import Path
from urllib.request import Request,urlopen
from flask import Flask,request,session,jsonify,send_from_directory
from zoneinfo import ZoneInfo

app=Flask(__name__,static_folder=None)
app.secret_key=os.environ.get("CODEBREW_SESSION_SECRET") or secrets.token_urlsafe(48)
app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Strict",SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")))
ROOT=Path(__file__).parent
DATA=Path(os.environ.get("CODEBREW_DATABASE_PATH",str(ROOT/"codebrew.json")))
ADMIN=os.environ.get("CODEBREW_ADMIN_PASSWORD","")
MAIL_TO=os.environ.get("CODEBREW_NOTIFICATION_EMAIL","Gavincws@gmail.com")
MAIL_KEY=os.environ.get("RESEND_API_KEY","")
MAIL_FROM=os.environ.get("CODEBREW_EMAIL_FROM","")
LOCK=threading.RLock()
RATE={}
LA=ZoneInfo("America/Los_Angeles")
def stamp():return dt.datetime.now(dt.timezone.utc).isoformat()
def today():return dt.datetime.now(LA).date()
def week():
 d=today()
 return d-dt.timedelta(days=d.weekday())
def seed():
 menu=[
 ("CODE RED","Signature drinks","drink","Raspberry-vanilla espresso latte. A sweet emergency pick-me-up.",5.75,"#b36a59"),
 ("STAT","Signature drinks","drink","Bold double espresso with silky milk.",5.25,"#896043"),
 ("TRAUMA","Signature drinks","drink","Dark chocolate mocha with rich espresso.",5.95,"#60402e"),
 ("VITAL SIGNS","Coffee classics","drink","Classic vanilla latte.",5.00,"#ae896a"),
 ("NIGHT SHIFT","Coffee classics","drink","Slow-steeped cold brew.",4.75,"#554236"),
 ("FIRST RESPONSE","Coffee classics","drink","Caramel espresso latte with sea salt.",5.50,"#a57650"),
 ("SHIFT SNACK","Snacks","snack","Prepackaged pastry. Selection varies.",3.25,"#cba17b"),
 ("ON-THE-GO BAR","Snacks","snack","Sealed snack bar.",2.50,"#ad9272")]
 return dict(menu=[dict(zip(("name","category","type","description","price","color"),r),id=i+1,active=1,sold_out=0) for i,r in enumerate(menu)],
  stops=[],offers=[dict(id=1,title="STUDENT FUEL",description="Discounts at selected student stops; show student ID.",code="",percent=0,eligibility="student",active=1,stop_id=None),dict(id=2,title="SHIFT PERKS",description="Healthcare appreciation offers coming soon.",code="",percent=0,eligibility="healthcare",active=1,stop_id=None)],
  orders=[],bookings=[],suggestions=[],prospects=[],settings=dict(ordering_paused=True,prep_minutes=10),outbox=[])
def read():
 if not DATA.exists():return seed()
 return json.loads(DATA.read_text())
def write(data):
 DATA.parent.mkdir(parents=True,exist_ok=True)
 temp=DATA.with_name(DATA.name+".tmp")
 temp.write_text(json.dumps(data,ensure_ascii=False))
 os.replace(temp,DATA)
def update(fn):
 with LOCK:
  d=read()
  answer=fn(d)
  write(d)
  return answer
def val(d,key,n=300,required=False):
 x=str(d.get(key,"") or "").strip()
 if len(x)>n or (required and not x):raise ValueError("Invalid "+key)
 return x
def num(x,lo=0,hi=100000):
 try:n=float(x)
 except:raise ValueError("Invalid number")
 if not lo<=n<=hi:raise ValueError("Number out of range")
 return n
def fail(message,status=400):return jsonify(error=message),status
def guard(name,limit=10,seconds=60):
 k=(request.remote_addr,name);now=time.time()
 with LOCK:
  arr=[x for x in RATE.get(k,[]) if now-x<seconds]
  if len(arr)>=limit:raise ValueError("Too many attempts; try again shortly.")
  arr.append(now);RATE[k]=arr
def require_owner(write=False):
 if not session.get("owner"):raise PermissionError()
 if write and not hmac.compare_digest(str(session.get("csrf","")),str(request.headers.get("X-CSRF-Token",""))):raise PermissionError()
def notify(d,kind,ref,subject,message,reply_to=""):
 d["outbox"].append(dict(id=secrets.token_hex(8),kind=kind,ref=str(ref),subject=subject,message=message,reply_to=reply_to,sent_at=None,created_at=stamp(),last_error=""))
def mail_loop():
 while True:
  try:
   if MAIL_KEY and MAIL_FROM and MAIL_TO:
    with LOCK:
     data=read()
     waiting=[dict(x) for x in data["outbox"] if not x.get("sent_at")][:10]
    for msg in waiting:
     p=dict(to=[MAIL_TO],subject=msg["subject"],text=msg["message"])
     p["from"]=MAIL_FROM
     if msg.get("reply_to"):p["reply_to"]=msg["reply_to"]
     req=Request("https://api.resend.com/emails",method="POST",data=json.dumps(p).encode(),headers={"Authorization":"Bearer "+MAIL_KEY,"Content-Type":"application/json","Idempotency-Key":"codebrew-"+msg["id"]})
     try:
      with urlopen(req,timeout=8) as res:
       if not json.load(res).get("id"):raise RuntimeError("Provider failed")
      def ok(d):
       for x in d["outbox"]:
        if x["id"]==msg["id"]:x["sent_at"]=stamp();x["last_error"]=""
      update(ok)
     except Exception:
      def err(d):
       for x in d["outbox"]:
        if x["id"]==msg["id"]:x["last_error"]="Delivery failed"
      update(err)
      break
  except Exception:pass
  time.sleep(45)
@app.errorhandler(ValueError)
def bad(e):return fail(str(e))
@app.errorhandler(PermissionError)
def unauthorized(e):return fail("Owner login required",401)
@app.after_request
def security(r):
 r.headers["X-Content-Type-Options"]="nosniff"
 r.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
 if request.path.startswith("/api/"):r.headers["Cache-Control"]="no-store"
 return r
@app.route("/")
@app.route("/owner")
def home():return send_from_directory(ROOT/"static","index.html")
@app.get("/api/bootstrap")
def bootstrap():
 d=read();first=str(week());last=str(week()+dt.timedelta(days=6))
 return jsonify(menu=[x for x in d["menu"] if x.get("active")],stops=sorted([s for s in d["stops"] if first<=s["date"]<=last],key=lambda x:(x["date"],x["start"])),offers=[x for x in d["offers"] if x.get("active")],settings=d["settings"],now=stamp())
@app.post("/api/orders")
def order():
 guard("orders",12)
 p=request.get_json(silent=True) or {}
 name=val(p,"name",90,True);phone=val(p,"phone",30);notes=val(p,"notes",500)
 incoming=p.get("items",[])
 if not isinstance(incoming,list) or not 1<=len(incoming)<=40:raise ValueError("Choose 1–40 items.")
 def save(d):
  if d["settings"]["ordering_paused"]:raise ValueError("Online orders are paused.")
  stop=next((s for s in d["stops"] if s["id"]==int(p.get("stop_id") or 0)),None)
  if not stop or not str(today())<=stop["date"]<=str(week()+dt.timedelta(days=6)):raise ValueError("Pickup stop unavailable.")
  catalog={x["id"]:x for x in d["menu"] if x.get("active") and not x.get("sold_out")}
  lines=[];subtotal=0
  for itm in incoming:
   m=catalog.get(int(itm.get("menu_id",0)));quantity=int(itm.get("quantity",1))
   if not m or not 1<=quantity<=20:raise ValueError("Invalid or sold out menu item.")
   snack=m["type"]=="snack"
   size="" if snack else (itm.get("size") if itm.get("size") in ("12 oz","16 oz") else "12 oz")
   temp="" if snack else (itm.get("temp") if itm.get("temp") in ("Hot","Iced") else "Iced")
   milk="" if snack else (itm.get("milk") if itm.get("milk") in ("Whole","2%","Nonfat","Oat","Almond","Soy","Lactose-free") else "Whole")
   flavor="" if snack else (itm.get("flavor") if itm.get("flavor") in ("None","Vanilla","Caramel","Hazelnut","Mocha","Raspberry") else "None")
   shot=bool(itm.get("extra_shot")) and not snack
   unit=round(float(m["price"])*100)+(75 if size=="16 oz" else 0)+(60 if milk in ("Oat","Almond","Soy","Lactose-free") else 0)+(50 if flavor not in ("None","") else 0)+(100 if shot else 0)
   subtotal+=unit*quantity
   lines.append(dict(menu_id=m["id"],name=m["name"],quantity=quantity,size=size,temp=temp,milk=milk,flavor=flavor,extra_shot=shot,unit_price=unit/100,line_total=unit*quantity/100))
  code=val(p,"promo_code",30).upper();percent=0
  if code:
   special=next((x for x in d["offers"] if x.get("active") and x.get("code","").upper()==code and int(x.get("percent",0))>0 and x.get("stop_id") in (None,stop["id"])),None)
   if not special:raise ValueError("Promo code invalid.")
   percent=int(special["percent"])
  discount=round(subtotal*percent/100)
  total=(subtotal-discount)/100
  token="CB-"+secrets.token_hex(6).upper()
  o=dict(id=max([x["id"] for x in d["orders"]]+[0])+1,code=token,name=name,phone=phone,notes=notes,stop_id=stop["id"],pickup=dict(stop),items=lines,subtotal=subtotal/100,discount=discount/100,total=total,promo_code=code,status="new",created_at=stamp(),payment_method="pay_at_pickup")
  d["orders"].insert(0,o)
  line_text="\n".join(str(x["quantity"])+" x "+x["name"]+" ("+x["size"]+", "+x["temp"]+", "+x["milk"]+")" for x in lines)
  notify(d,"order",token,"CODE BREW - New order "+token,"Customer: "+name+"\nPhone: "+phone+"\nStop: "+stop["name"]+"\nAddress: "+stop["address"]+"\nDate: "+stop["date"]+"\nItems:\n"+line_text+"\nTotal at pickup: USD "+str(total)+"\nNotes: "+notes)
  return dict(code=token,total=total,status="new")
 return jsonify(update(save)),201
@app.get("/api/orders/<code>")
def tracking(code):
 guard("tracking",40)
 if not re.fullmatch(r"CB-[0-9A-F]{12}",code.upper()):return fail("Order not found",404)
 o=next((x for x in read()["orders"] if x["code"]==code.upper()),None)
 if not o:return fail("Order not found",404)
 return jsonify(order={k:o[k] for k in ("code","name","status","total","created_at","payment_method","items","pickup")})
@app.post("/api/bookings")
def booking():
 guard("bookings",6)
 p=request.get_json(silent=True) or {}
 name=val(p,"name",90,True);email=val(p,"email",160,True)
 if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):raise ValueError("Enter valid email")
 venue=val(p,"venue",160,True);event_date=val(p,"event_date",10,True)
 dt.date.fromisoformat(event_date)
 guests=int(num(p.get("guests"),1,10000));notes=val(p,"notes",1600)
 def save(d):
  d["bookings"].insert(0,dict(id=max([x["id"] for x in d["bookings"]]+[0])+1,name=name,email=email,venue=venue,event_date=event_date,guests=guests,notes=notes,status="new",created_at=stamp()))
  notify(d,"booking",email,"CODE BREW - New event request","Name: "+name+"\nEmail: "+email+"\nVenue: "+venue+"\nDate: "+event_date+"\nGuests: "+str(guests)+"\nNotes: "+notes,email)
 update(save);return jsonify(ok=True),201
@app.post("/api/suggestions")
def suggest():
 guard("suggestions",8)
 p=request.get_json(silent=True) or {}
 place=val(p,"place",180,True);reason=val(p,"reason",600)
 def save(d):
  d["suggestions"].insert(0,dict(id=max([x["id"] for x in d["suggestions"]]+[0])+1,place=place,reason=reason,created_at=stamp()))
  notify(d,"suggestion",place,"CODE BREW - New location suggestion","Place: "+place+"\nReason: "+reason)
 update(save);return jsonify(ok=True),201
@app.get("/api/admin/me")
def me():return jsonify(authenticated=bool(session.get("owner")),csrf=session.get("csrf") if session.get("owner") else None)
@app.post("/api/admin/login")
def login():
 guard("login",8,600)
 p=request.get_json(silent=True) or {}
 if not ADMIN or len(ADMIN)<12 or not hmac.compare_digest(val(p,"password",1000),ADMIN):return fail("Incorrect owner password",401)
 session.clear();session["owner"]=True;session["csrf"]=secrets.token_urlsafe(24)
 return jsonify(authenticated=True,csrf=session["csrf"])
@app.post("/api/admin/logout")
def logout():session.clear();return jsonify(ok=True)
@app.get("/api/admin/data")
def owner_data():
 require_owner()
 d=read()
 d["notifications"]=dict(configured=bool(MAIL_KEY and MAIL_FROM),recipient=MAIL_TO,pending=len([x for x in d["outbox"] if not x.get("sent_at")]),sent=len([x for x in d["outbox"] if x.get("sent_at")]),last_error="")
 d.pop("outbox",None)
 return jsonify(d)
@app.route("/api/admin/<resource>",methods=["POST","PUT"])
@app.route("/api/admin/<resource>/<int:ident>",methods=["PUT","PATCH","DELETE"])
def owner_edit(resource,ident=None):
 require_owner(True)
 if resource not in ("menu","stops","offers","orders","bookings","prospects","settings"):return fail("Not found",404)
 p=request.get_json(silent=True) or {}
 def save(d):
  if resource=="settings" and request.method=="PUT":
   d["settings"]={"ordering_paused":bool(p.get("ordering_paused")),"prep_minutes":int(num(p.get("prep_minutes",10),1,120))}
   return dict(ok=True)
  if resource in ("orders","bookings") and request.method=="PATCH" and ident:
   allowed=("new","preparing","ready","collected","cancelled") if resource=="orders" else ("new","contacted","confirmed","declined")
   status=val(p,"status",20,True)
   if status not in allowed:raise ValueError("Invalid status.")
   x=next((x for x in d[resource] if x["id"]==ident),None)
   if not x:raise ValueError("Entry not found.")
   x["status"]=status;return dict(ok=True)
  if resource not in ("menu","stops","offers","prospects"):raise ValueError("Unsupported operation.")
  if request.method=="DELETE":
   d[resource]=[x for x in d[resource] if x["id"]!=ident]
   return dict(ok=True)
  if resource=="menu":
   kind=val(p,"type",10,True)
   if kind not in ("drink","snack"):raise ValueError("Invalid type")
   x=dict(name=val(p,"name",100,True),category=val(p,"category",50,True),type=kind,description=val(p,"description",350,True),price=num(p.get("price"),0,150),color=val(p,"color",7) or "#a87554",active=int(str(p.get("active",1)).lower() in ("true","1")),sold_out=int(str(p.get("sold_out",0)).lower() in ("true","1")))
  elif resource=="stops":
   x={k:val(p,k,180,True) for k in ("name","address","date","start","end")}
   dt.date.fromisoformat(x["date"])
   if not re.fullmatch(r"[0-2]\d:[0-5]\d",x["start"]) or not re.fullmatch(r"[0-2]\d:[0-5]\d",x["end"]) or x["end"]<=x["start"]:raise ValueError("Invalid time")
   x.update(lat=None if p.get("lat") in ("",None) else num(p["lat"],-90,90),lng=None if p.get("lng") in ("",None) else num(p["lng"],-180,180),offer=val(p,"offer",180))
  elif resource=="offers":
   eligibility=val(p,"eligibility",20) or "everyone"
   if eligibility not in ("everyone","student","healthcare"):raise ValueError("Invalid eligibility")
   x=dict(title=val(p,"title",100,True),description=val(p,"description",450,True),code=val(p,"code",30).upper(),percent=int(num(p.get("percent",0),0,90)),eligibility=eligibility,active=int(str(p.get("active",1)).lower() in ("true","1")),stop_id=int(p["stop_id"]) if p.get("stop_id") else None)
  else:
   x=dict(name=val(p,"name",160,True),category=val(p,"category",90),address=val(p,"address",240),lat=None if p.get("lat") in ("",None) else num(p["lat"],-90,90),lng=None if p.get("lng") in ("",None) else num(p["lng"],-180,180))
  if request.method=="POST":
   x["id"]=max([z["id"] for z in d[resource]]+[0])+1
   d[resource].append(x);return dict(ok=True,id=x["id"])
  old=next((z for z in d[resource] if z["id"]==ident),None)
  if not old:raise ValueError("Item not found")
  old.update(x);return dict(ok=True)
 return jsonify(update(save))

DATA.parent.mkdir(parents=True,exist_ok=True)
if not DATA.exists():write(seed())
threading.Thread(target=mail_loop,daemon=True).start()
if __name__=="__main__":app.run(host="0.0.0.0",port=int(os.environ.get("PORT","8000")))
