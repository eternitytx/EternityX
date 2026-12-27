"""Write-only, opt-in ChatGPT web capture."""
import json
import re
import secrets
import time
from io import BytesIO
from pathlib import Path
from typing import Literal
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import Depends
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

import agent_queue
import automation_policy as policy
import learn_store as records
from adapters.eternityx.learning import permitted_turn, extract
from memory import digest, secret

PATHS = {"/chatgpt/pair", "/chatgpt/check", "/chatgpt/turn", "/chatgpt/extension.zip"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS chatgpt_links(
 client TEXT PRIMARY KEY, purpose TEXT NOT NULL, bearer TEXT UNIQUE, refresh TEXT UNIQUE,
 until INTEGER NOT NULL, cursor INTEGER DEFAULT 0, last_event TEXT DEFAULT '', accepted INTEGER DEFAULT 0,
 generation INTEGER NOT NULL, epoch TEXT);
CREATE TABLE IF NOT EXISTS chatgpt_review_grants(
 client TEXT PRIMARY KEY REFERENCES chatgpt_links(client) ON DELETE CASCADE, binding TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS chatgpt_review_forget AFTER DELETE ON chatgpt_links BEGIN
 DELETE FROM chatgpt_review_grants WHERE client=OLD.client;
END;
CREATE TRIGGER IF NOT EXISTS chatgpt_forget AFTER DELETE ON clients BEGIN
 DELETE FROM chatgpt_links WHERE client=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS chatgpt_leave AFTER DELETE ON members BEGIN
 DELETE FROM clients WHERE project=OLD.project AND user=OLD.user AND id IN (SELECT client FROM chatgpt_links);
END;
"""


def require(ok):
    if not ok:
        raise PermissionError("invalid_grant")


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def code():
    return secrets.token_urlsafe(32)


class Delivery(records.Delivery):
    channel: Literal["chatgpt"]


def package():
    buf = BytesIO()
    folder = Path(__file__).resolve().parent/"chatgpt_extension"
    with ZipFile(buf, "w", ZIP_DEFLATED) as z:
        for name in ("manifest.json","popup.html","popup.js","worker.js","capture.js"):
            z.writestr(name, (folder/name).read_bytes())
    return buf.getvalue()


class Bridge:
    def __init__(self, store):
        self.store = store
        self.pending = {}

    def mount(self, app, queue, network, admin):
        self.queue = queue
        self.origin = network.web.origin if network and network.web else ""
        app.state.chatgpt = self
        with self.store.db() as db:
            db.executescript(SCHEMA)

        @app.post("/v1/studio/chatgpt")
        def manage(p: dict, c=Depends(admin)):
            require(c["private"] and c["client"] != "Studio Picture Review")
            if not self.origin:
                return dict(enabled=False)
            who = records.identity(c)
            op = p.get("op")
            with self.store.db(True) as db:
                require(agent_queue.authorized(db, who, c["id"]))
                result = dict(enabled=True, origin=self.origin)
                import web_review
                option = web_review.option(db, self.queue, who)
                if option:
                    result["review"] = dict(model=option[0].model, plain=option[0].url.startswith("http://"),
                                            selection=option[1])
                if op == "grant":
                    require(p.get("purpose") == "capture" and p.get("consent") is True)
                    require(records.settings(db,who)["enabled"] and policy.mode(db,who)!="paused")
                    pin = secrets.token_urlsafe(18)
                    grant = (who, c["id"])
                    if p.get("review"):
                        require(option and p["review"] == option[1])
                        grant += (option[1],)
                    self.remember(pin, grant)
                    result.update(pin=pin)
                elif op == "revoke":
                    purpose = p.get("purpose")
                    require(p.get("confirm") is True and purpose in (None, "capture"))
                    db.execute("""DELETE FROM clients WHERE project=? AND user=?
                        AND id IN (SELECT client FROM chatgpt_links WHERE purpose='capture')""", who)
                    for k,(_,v) in list(self.pending.items()):
                        if v[0] == who:
                            self.pending.pop(k,None)
                else:
                    require(op=="status")
                result["links"] = [dict(r) for r in db.execute("""SELECT l.purpose,c.expires,l.cursor,l.accepted
                    FROM chatgpt_links l JOIN clients c ON c.id=l.client
                    WHERE c.project=? AND c.user=? AND l.purpose='capture' AND c.expires>?""",(*who,time.time()))]
                return result

    def remember(self, key, data):
        now = time.time()
        for k,(expiry,_) in list(self.pending.items()):
            if expiry < now:
                self.pending.pop(k,None)
        require(len(self.pending)<1024)
        self.pending[digest(key)] = now+300, data

    def consume(self, key):
        require(isinstance(key,str) and 1<=len(key)<=80)
        expires,data = self.pending.pop(digest(key),(0,None))
        require(expires > time.time())
        return data

    def enroll(self, db, grant):
        who, session = grant[:2]
        require(agent_queue.authorized(db, who, session))
        require(records.settings(db,who)["enabled"] and policy.mode(db,who)!="paused")
        ttl = 7 * 86400
        # Only the scoped capture token leaves this function.
        key = self.store.issue(who[1],who[0],"ChatGPT Web","write",True,ttl=ttl,register=False,_db=db)
        client = self.store.auth(key,_db=db)["id"]
        token = code()
        records.bind(db,who,client,True,"chatgpt","ChatGPT Web")
        records.pin(db,who,client,digest(token))
        marker = policy.hold.capture_marker(db,who,client)
        db.execute("""INSERT INTO chatgpt_links(client,purpose,bearer,until,generation,epoch)
            VALUES(?,'capture',?,?,?,?)""",(client,digest(token),int(time.time())+ttl,
            policy.generation(db,who),marker["epoch"] if marker else None))
        if len(grant) == 3:
            import web_review
            web_review.authorize(db, self.queue, who, client, grant[2])
        return token

    def actor(self,db,token):
        require(isinstance(token,str) and re.fullmatch(r"[\w-]{43}",token,re.ASCII))
        r=db.execute("""SELECT c.id,c.project,c.user,c.client,c.access,c.private,c.auto,c.expires,0 AS network,l.until,l.cursor,
            l.last_event,l.accepted,l.generation,l.epoch FROM chatgpt_links l JOIN clients c ON c.id=l.client
            JOIN members m ON m.user=c.user AND m.project=c.project
            WHERE l.bearer=? AND l.purpose='capture' AND c.private=1 AND c.expires>?""",
            (digest(token),time.time())).fetchone()
        require(r and r["until"]>time.time() and r["access"]=="write")
        who=records.identity(r)
        require(policy.mode(db,who)!="paused" and r["generation"]==policy.generation(db,who))
        return dict(r)

    def capture(self,token,data):
        require(set(data)=={"sequence","text","sent","id"})
        seq,text,sent,event=(data[k] for k in ("sequence","text","sent","id"))
        require(type(seq) is int and type(sent) is int and isinstance(text,str) and 1<len(text)<=220)
        require(re.fullmatch("[a-f0-9]{32}",event))
        with self.store.db(True) as db:
            actor=self.actor(db,token)
            who=records.identity(actor)
            client=actor["id"]
            grant=records.active(db,who,client)
            require(grant and records.settings(db,who)["enabled"] and records.permitted(db,who,grant))
            stamp=digest(event)
            if seq==actor["cursor"] and stamp==actor["last_event"]:
                return dict(sequence=seq, accepted=actor["accepted"],status="duplicate")
            require(seq==actor["cursor"]+1 and stamp!=actor["last_event"])
            require(grant["since"]<=sent<=time.time()+30 and time.time()-sent<=300)
            marker=policy.hold.capture_marker(db,who,client)
            require(actor["epoch"]==(marker["epoch"] if marker else None))
            parts=extract(text) if records.safe(text) and not secret(text) and permitted_turn(text) else []
            outcome=dict(status="ignored",accepted=0)
            if parts:
                delivery=Delivery(channel="chatgpt",epoch=actor["epoch"],event_id=stamp,occurred_at=sent,items=parts)
                outcome=records.enqueue(self.queue,actor,delivery,digest(token),transaction=db)
                require(outcome["status"] in ("queued","duplicate","ignored"))
            db.execute("UPDATE chatgpt_links SET cursor=?,last_event=?,accepted=? WHERE client=?",
                       (seq,stamp,outcome["accepted"],client))
        return dict(sequence=seq,accepted=outcome["accepted"],status=outcome["status"])

    def dispatch(self,path,method,p,token):
        if method=="GET" and path=="/chatgpt/extension.zip":
            return Response(package(),media_type="application/zip",
                headers={"Content-Disposition":'attachment; filename="etxm-chatgpt.zip"'})
        if method=="POST":
            if path=="/chatgpt/pair":
                require(set(p)=={"pin","consent"} and p["consent"] is True)
                with self.store.db(True) as db:
                    key=self.enroll(db,self.consume(p["pin"]))
                return dict(token=key,sequence=0,now=int(time.time()))
            if path=="/chatgpt/check":
                require(p=={})
                with self.store.db() as db:
                    actor=self.actor(db,token)
                    who=records.identity(actor)
                    grant=records.active(db,who,actor["id"])
                    marker=policy.hold.capture_marker(db,who,actor["id"])
                    require(actor["epoch"]==(marker["epoch"] if marker else None))
                    require(records.settings(db,who)["enabled"] and records.permitted(db,who,grant))
                    return dict(enabled=True)
            if path=="/chatgpt/turn":
                return self.capture(token,p)
        raise PermissionError()

    async def route(self, gateway, scope, receive, send, peer):
        h=Headers(scope=scope)
        path=scope["path"]
        method=scope["method"]
        try:
            require(self.origin and gateway.network.web.accepts(peer,h))
            require(path in PATHS and scope["raw_path"]==path.encode() and not scope.get("root_path"))
            require(gateway.budget.take(("chatgpt",path,peer),240))
            require(len(h.getlist("authorization"))<=1 and "x-api-key" not in h)
            auth=h.get("authorization","")
            token=auth[7:] if auth.startswith("Bearer ") else ""
            require(not scope["query_string"])
            require(method in ("GET","POST") and len(h.getlist("content-length"))<=1
                    and "transfer-encoding" not in h and "content-encoding" not in h
                    and 0<=int(h.get("content-length","0"))<=65536)
            p={}
            if method=="POST":
                raw=await Request(scope,receive).body()
                require(len(raw)<=8192 and h.get("content-type","").split(";")[0].strip()=="application/json")
                p=json.loads(raw,object_pairs_hook=unique)
                require(type(p) is dict)
            reply=await run_in_threadpool(self.dispatch,path,method,p,token)
            if not isinstance(reply,Response):
                reply=JSONResponse(reply)
        except records.Full:
            reply=JSONResponse({"error":"slow_down"},429)
        except (ValueError,TypeError,KeyError,PermissionError,RecursionError):
            reply=JSONResponse({"error":"invalid_grant"},400)
        reply.headers.update({"Cache-Control":"no-store","Referrer-Policy":"no-referrer",
                              "X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY"})
        await reply(scope,receive,send)
