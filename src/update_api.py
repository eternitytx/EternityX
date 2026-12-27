"""Authenticated operator controls. Never accept a URL, executable or path."""
import fcntl
import os
from pathlib import Path
from fastapi import Depends
from starlette.responses import JSONResponse

import server_update as updates


class Activity:
    def __init__(self, app, folder):
        self.app, self.folder = app, folder

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/health":
            return await self.app(scope, receive, send)
        with (self.folder/"activity").open("a") as gate:
            try:
                fcntl.flock(gate, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return await JSONResponse({"detail":"服务升级中，请稍后重试"}, 503)(scope, receive, send)
            try:
                await self.app(scope, receive, send)
            finally:
                if scope["path"] not in ("/v1/studio/version", "/v1/capabilities"):
                    os.utime(gate.fileno())


def mount(app, store, admin):
    root = Path(store.root).resolve().parent
    folder = root/"updates"
    managed = folder.is_dir() and (root/"current").is_symlink() and (
        (updates.PRIVATE and root == Path.home()/"EternityX") or
        (not updates.PRIVATE and os.getenv("ETXM_MANAGED_ROOT") == str(root)))
    if managed:
        app.add_middleware(Activity, folder=folder)
        (folder/"activity").touch()

    @app.post("/v1/studio/server-update")
    def control(p: dict, c=Depends(admin)):
        from local_keys import identity
        if not managed:
            return dict(state="unmanaged")
        if not c["private"] or identity(root) != (c["user"], c["project"]):
            return dict(state="restricted")
        op = p.get("op")
        if op != "status":
            with (folder/"lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return dict(state="busy")
                if op == "policy" and p.get("mode") in ("idle","off","confirm") and p.get("channel") in updates.CHANNELS:
                    updates.save(folder/"policy", dict(mode=p["mode"], channel=p["channel"]))
                    (folder/"approval").unlink(missing_ok=True)
                    (folder/"status").unlink(missing_ok=True)
                    (folder/"check").unlink(missing_ok=True)
                    if p["mode"] != "off":
                        (folder/"check").touch()
                elif op == "approve":
                    status = updates.read(folder/"status", {})
                    if status.get("state") != "available" or p.get("release") != status.get("release"):
                        return dict(state="stale")
                    updates.save(folder/"approval", status["release"])
                    (folder/"check").touch()
                elif op == "check":
                    (folder/"check").touch()
                else:
                    return JSONResponse({"detail":"更新参数无效"}, 422)
        state = updates.read(folder/"status", {"state":"waiting"})
        return dict(state, policy=updates.read(folder/"policy", updates.DEFAULT),
                    channels=updates.CHANNELS, current=(root/"current").readlink().name,
                    queued=(folder/"check").exists())
