from ipaddress import IPv4Network
import base64
import hashlib
from pathlib import Path
import re
import tempfile
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from test_store import Stub, Store, app_for
from http_api import Network, NetworkAPI
from web_portal import WebAccess
import learn_store
import chatgpt_web as web


class Integration(TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        s=self.store=Store(root/"data",Stub())
        self.owner=s.issue("demo","test","Studio","studio",True)
        self.user=s.auth(self.owner)
        self.origin="https://example.org"
        access=WebAccess(self.origin,"192.0.2.2","demo","test",root)
        net=Network("192.0.2.3",19742,(IPv4Network("192.0.2.0/24"),),access)
        app=app_for(s,19741,net,agent_providers={})
        self.queue=app.state.chatgpt.queue
        gateway=NetworkAPI(app,s,19741,net)
        async def server(scope,receive,send):
            if scope["type"]=="http" and scope["path"]!="/v1/studio/chatgpt":
                scope.update(server=(net.address,net.port),client=(access.proxy,12346))
                return await gateway(scope,receive,send)
            await app(scope,receive,send)
        self.http=self.enterContext(TestClient(server,base_url=self.origin,follow_redirects=False))

    def manage(self,**data):
        res=self.http.post("/v1/studio/chatgpt",json=data,headers={
            "Host":"127.0.0.1:19741","Authorization":"Bearer "+self.owner})
        self.assertEqual(res.status_code,200)
        return res.json()

    def test_capture(self):
        with self.store.db(True) as db:
            learn_store.bump(db,("test","demo"))
            db.execute("UPDATE learn_settings SET enabled=1")
            db.execute("""INSERT INTO automation_modes VALUES('test','demo','managed',2,'{}','{}','now')""")
        pin=self.manage(op="grant",purpose="capture",consent=True)["pin"]
        pair=dict(pin=pin,consent=True)
        result=self.http.post("/chatgpt/pair",json=pair).json()
        self.assertEqual(self.http.post("/chatgpt/pair",json=pair).status_code,400)
        auth={"Authorization":"Bearer "+result["token"]}
        data=dict(sequence=1,text="请记住，我习惯用蓝色墨水写日记。",sent=result["now"],id="b"*32)
        def turn(**changes):
            return self.http.post("/chatgpt/turn",headers=auth,json=dict(data,**changes))
        self.assertTrue(self.http.post("/chatgpt/check",headers=auth,json={}).json()["enabled"])
        self.assertEqual(turn(sequence=2).status_code,400)
        self.assertEqual(turn().json()["accepted"],1)
        self.assertEqual(turn().json()["status"],"duplicate")
        import learn_worker
        item=learn_worker._claim(self.store,False)
        if item:
            learn_worker._local(self.queue,item)
        self.assertEqual(turn(sequence=2,id="c"*32,text="不要记忆，我喜欢白纸。").json()["accepted"],0)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM learn_events WHERE channel='chatgpt'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM notes WHERE status='active'").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT status FROM learn_events WHERE channel='chatgpt'").fetchone()[0],"pending")
        self.assertEqual(self.http.get(web.MCP,headers=auth).status_code,401)
        self.manage(op="revoke",confirm=True)
        self.assertEqual(turn().status_code,400)

    def test_manual(self):
        callback="https://chatgpt.com/connector/oauth/fixture_test"
        folder=Path(self.store.root).parent/"config"
        folder.mkdir(mode=0o700,exist_ok=True)
        config=folder/"chatgpt-callback.txt"
        config.write_text(callback)
        config.chmod(0o600)
        self.recall("etxm-chatgpt",callback)

    def test_studio_consent(self):
        self.recall(web.CLIENT,web.REDIRECT,studio=True)

    def test_recall(self):
        self.recall(web.CLIENT,web.REDIRECT)

    def recall(self,client,redirect,studio=False):
        self.store.save(self.user, dict(title="墨水",body="写日记时我通常使用蓝色墨水。",kind="preference"))
        self.assertEqual(self.http.get(web.META+web.MCP).json()["resource"], self.origin+web.MCP)
        pin=self.manage(op="grant",purpose="recall",consent=True)["pin"]
        verifier=web.code()
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        request=dict(client_id=client,redirect_uri=redirect,response_type="code",
                     resource=self.origin+web.MCP,code_challenge_method="S256",code_challenge=challenge,state="xyz")
        url="/chatgpt/authorize"
        self.assertEqual(self.http.get(url,params=dict(request,redirect_uri="https://example.invalid")).status_code,400)
        ticket=re.search('name="ticket" value="([^"]+)"',self.http.get(url,params=request).text)[1]
        if studio:
            self.assertEqual(self.manage(op="recall_identity")["user"], "demo")
            result=self.manage(op="approve_recall",consent=True,purpose="recall",ticket=ticket)
            location=result["redirect"]
            self.assertEqual(self.http.post(url,data=dict(ticket=ticket,pin=pin),
                headers={"Origin":self.origin}).status_code,400)
        else:
            auth=self.http.post(url,data=dict(ticket=ticket,pin=pin),headers={"Origin":self.origin})
            location=auth.headers["location"]
        self.assertTrue(location.startswith(redirect+"?"))
        params=parse_qs(urlsplit(location).query)
        exchange=dict(client_id=client,redirect_uri=redirect,grant_type="authorization_code",
                      code=params["code"][0],code_verifier=verifier)
        result=self.http.post("/chatgpt/token",data=exchange).json()
        self.assertEqual(self.http.post("/chatgpt/token",data=exchange).status_code,400)
        headers={"Authorization":"Bearer "+result["access_token"],"Accept":"application/json, text/event-stream"}
        def rpc(method,**params):
            return self.http.post(web.MCP,headers=headers,json=dict(jsonrpc="2.0",method=method,id=1,params=params))
        tools=rpc("tools/list").json()["result"]["tools"]
        self.assertEqual([x["name"] for x in tools],["eternityx_recall"])
        self.assertIn("蓝色墨水",str(rpc("tools/call",name="eternityx_recall",arguments=dict(topic="蓝色墨水")).json()))
        if client=="etxm-chatgpt":
            form=dict(grant_type="refresh_token",refresh_token=result["refresh_token"],client_id=web.CLIENT)
            self.assertEqual(self.http.post("/chatgpt/token",data=form).status_code,400)
            self.assertEqual(self.http.post("/chatgpt/token",data=dict(form,client_id=client)).status_code,200)
        state=self.manage(op="revoke",purpose="capture",confirm=True)
        self.assertEqual([(link["purpose"],link["cursor"],link["accepted"]) for link in state["links"]],
                         [("recall",1,1)])
        self.manage(op="revoke",purpose="recall",confirm=True)
        self.assertEqual(rpc("tools/list").status_code,401)
