"""Standalone release supervisor. No server imports, credentials or remote commands."""
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PRIVATE = False
KEY = "b1bd219c9df7790ac0c96a572b1335a1de16c707ca1c9ecfbd3a61f893812ccf"
CHANNELS = ("private",) if PRIVATE else ("stable", "beta")
DEFAULT = dict(mode="idle" if PRIVATE else "confirm", channel=CHANNELS[0])
LIMIT = 64 << 20


def require(condition):
    if not condition:
        raise ValueError("invalid release or installation")


def read(path, default=None):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(json.dumps(value, ensure_ascii=False).encode())
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def manifest(raw, channel, key):
    require(len(raw) <= 16384 and channel in CHANNELS)
    packet = json.loads(raw)
    data = packet["payload"].encode()
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(bytes.fromhex(packet["signature"]), data)
    m = json.loads(data)
    require(set(m) == {"channel","base","version","serial","sha256","notes","migration"})
    require(m["channel"] == channel and re.fullmatch("[a-f0-9]{64}", m["sha256"]))
    require(all(re.fullmatch("[a-f0-9]{7,40}", m[k]) for k in ("version","base")))
    require(type(m["serial"]) is int and m["serial"] > 0 and type(m["migration"]) is bool)
    require(isinstance(m["notes"], str) and len(m["notes"]) <= 600)
    return m


def fetch(folder, channel, name, limit):
    if PRIVATE:
        path = folder / "inbox" / name
        if not path.exists() and name == "manifest.json":
            return None
        require(path.is_file() and not path.is_symlink())
        source = path.open("rb")
    else:
        url = f"https://github.com/eternitytx/EternityX/releases/download/etxm-{channel}/{name}"
        try:
            source = urllib.request.urlopen(url, timeout=12)
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and name == "manifest.json":
                return None
            raise
    with source:
        raw = source.read(limit + 1)
        require(len(raw) <= limit)
        return raw


def stage(root, release, raw):
    require(hashlib.sha256(raw).hexdigest() == release["sha256"])
    target = root / "releases" / release["version"]
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp, zipfile.ZipFile(io.BytesIO(raw)) as z:
        base = Path(tmp)
        require(len(z.infolist()) <= 6000 and sum(i.file_size for i in z.infolist()) < 256 << 20)
        for info in z.infolist():
            name = Path(info.filename)
            require(not name.is_absolute() and ".." not in name.parts and ".runtime" not in name.parts)
            require((info.external_attr >> 16) & 0o170000 != 0o120000)
            if info.is_dir():
                continue
            p = base / name
            p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with p.open("xb") as dest:
                dest.write(z.read(info))
            p.chmod(0o700 if (info.external_attr >> 16) & 0o111 else 0o600)
        require((base / ("mac/service" if PRIVATE else "src/eternityx.py")).is_file())
        if (base/"requirements.lock").read_bytes() != (root/"current/requirements.lock").read_bytes():
            return False
        if PRIVATE:
            (base/".runtime").symlink_to("../../runtime")
        require(not target.exists() and not target.is_symlink())
        base.rename(target)
        return True


def backup(root, version):
    dst = root / "backups" / ("update-" + version + "-" + str(time.time_ns()))
    dst.mkdir(mode=0o700, parents=True)
    for name in ("data","config","vault","archives",".data.serving"):
        src = root/name
        if src.is_dir():
            require(not src.is_symlink())
            shutil.copytree(src, dst/name, symlinks=True)
    require((dst/"data/eternityx.sqlite").is_file())
    for path in (dst/"data").glob("*.sqlite"):
        with contextlib.closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
            require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)])
    return dst


def verify_data(snapshot, root):
    # Compatible releases may add rows. Never silently accept a missing ID or grant.
    paths = [p/"data/eternityx.sqlite" for p in (snapshot,root)]
    with contextlib.ExitStack() as stack:
        prior, live = [stack.enter_context(contextlib.closing(
            sqlite3.connect(p.as_uri()+"?mode=ro", uri=True))) for p in paths]
        live.execute("BEGIN")
        tables = {row[0] for row in prior.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("notes","revisions","members","clients","network_grants","learn_clients",
                      "learn_installations","keeper_grants","automation_lookup_grants",
                      "astra_delegation","agent_private","draft_access"):
            if table not in tables:
                continue
            cols = [r[1] for r in prior.execute(f"PRAGMA table_info({table})") if r[5]]
            if not cols:
                cols = [r[1] for r in prior.execute(f"PRAGMA table_info({table})")]
            require(all(re.fullmatch(r"\w+", c) for c in cols))
            query = f"SELECT {','.join(cols)} FROM {table}"
            require(set(prior.execute(query)) <= set(live.execute(query)))
    for name in ("config/studio.json",):
        if (snapshot/name).is_file():
            require((snapshot/name).read_bytes() == (root/name).read_bytes())


def point(root, version):
    require(re.fullmatch("[a-f0-9]{7,40}", version))
    tmp = root / (".next-" + str(time.time_ns()))
    tmp.symlink_to("releases/" + version)
    os.replace(tmp, root/"current")


def quiet(root, now):
    stamp = root/"updates/activity"
    if not stamp.exists() or now - stamp.stat().st_mtime < 900:
        return False
    with contextlib.closing(sqlite3.connect((root/"data/eternityx.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
        for table, column in (("agent_ledger","status"),("draft_checks","state"),
                              ("astra_full_jobs","state"),("project_briefs","state")):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                if db.execute(f"SELECT 1 FROM {table} WHERE {column}='running' LIMIT 1").fetchone():
                    return False
    return True


class Supervisor:
    def __init__(self, root, service):
        self.root, self.service = root, service
        self.folder = root/"updates"
        self.folder.mkdir(mode=0o700, exist_ok=True)
        self.journal = self.folder/"transaction"
        self.status = self.folder/"status"

    def recover(self):
        txn = read(self.journal)
        if txn:
            self.service.stop()
            point(self.root, txn["old"])
            self.service.start()
            self.service.verify()
            save(self.folder/"failed", txn["digest"])
            save(self.status, dict(state="rolled_back", checked=int(time.time())))
            self.journal.unlink()

    def apply(self, m, old):
        save(self.journal, dict(old=old, digest=m["sha256"]))
        try:
            self.service.stop()
            snapshot = backup(self.root, old)
            point(self.root, m["version"])
            self.service.start()
            self.service.verify()
            verify_data(snapshot, self.root)
            save(self.folder/"serial", m["serial"])
            save(self.status, dict(state="installed", checked=int(time.time()), version=m["version"]))
            self.journal.unlink()
        except BaseException:
            self.recover()
            raise

    def tick(self):
        with (self.folder/"lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self.journal.exists():
                self.recover()
                return
            try:
                self.check()
            except Exception:
                if read(self.status, {}).get("state") != "rolled_back" and not self.journal.exists():
                    save(self.status, dict(state="error", checked=int(time.time())))
                raise

    def check(self):
        f = self.folder
        now = int(time.time())
        cfg = read(f/"policy", DEFAULT)
        channel = cfg["channel"]
        require(channel in CHANNELS)
        state = read(self.status, {})
        forced = (f/"check").exists()
        if PRIVATE and cfg["mode"] != "off" and (f/"inbox/manifest.json").is_file():
            forced |= (f/"inbox/manifest.json").stat().st_mtime > state.get("checked", 0) + 1
        if (not forced and cfg["mode"] == "idle" and state.get("state") == "available"
                and now - state.get("checked", 0) < 86400 and not quiet(self.root, now)):
            return
        if not forced and (cfg["mode"] == "off" or
                           (now - state.get("checked", 0) < 86400 and
                            not (cfg["mode"] == "idle" and state.get("state") == "available"))):
            return
        (f/"check").unlink(missing_ok=True)
        old = (self.root/"current").readlink().name
        raw = fetch(f, channel, "manifest.json", 16384)
        if raw is None:
            save(self.status, dict(state="empty", checked=now))
            return
        m = manifest(raw, channel, KEY)
        if m["version"] == old or m["serial"] <= read(f/"serial", 0):
            save(self.status, dict(state="current", checked=now))
            return
        if m["base"] != old or m["migration"]:
            save(self.status, dict(state="manual", checked=now, release=m))
            return
        if m["sha256"] == read(f/"failed"):
            save(self.status, dict(state="rolled_back", checked=now))
            return
        approved = read(f/"approval") == m
        save(self.status, dict(state="available", checked=now, release=m))
        if not approved and (cfg["mode"] != "idle" or not quiet(self.root, now)):
            return
        archive = fetch(f, channel, m["sha256"]+".zip", LIMIT)
        with (f/"activity").open("a") as gate:
            try:
                fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                (f/"check").touch()
                return
            if cfg != read(f/"policy", DEFAULT) or (approved and read(f/"approval") != m):
                return
            if not approved and not quiet(self.root, time.time()):
                return
            self.service.verify()
            if not stage(self.root, m, archive):
                save(self.status, dict(state="manual", checked=now, release=m))
                return
            (f/"approval").unlink(missing_ok=True)
            self.apply(m, old)
