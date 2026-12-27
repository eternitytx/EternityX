"""Non-secret Studio checkpoints. No change to the memory/backup schema."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
from typing import Literal

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field
from ranking import require_reader

from etxm.__main__ import STEPS


class Checkpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    step: int = Field(ge=1, le=7)
    state: Literal["active", "later", "done", "skipped"]
    revision: int = Field(ge=0, le=2147483647)


def location(root, project, user, created):
    root = Path(root).resolve()
    raw = json.dumps([root.name, project, user, created]).encode()
    return root.parent / ".etxm-guide", hashlib.sha256(raw).hexdigest()


@contextmanager
def directory(folder, create):
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError("引导目录权限不正确")
        yield fd
    finally:
        os.close(fd)


def load(folder, key):
    try:
        with directory(folder, False) as fd:
            f = os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(f, "rb") as src:
                if not stat.S_ISREG(os.fstat(f).st_mode):
                    raise ValueError("无效的引导记录")
                return Checkpoint.model_validate_json(src.read(256)).model_dump()
    except FileNotFoundError:
        return None


def save(folder, key, data):
    with directory(folder, True) as fd:
        temp = secrets.token_hex(16)
        out = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
        try:
            with os.fdopen(out, "w") as dst:
                json.dump(data, dst)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(temp, key, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            try:
                os.unlink(temp, dir_fd=fd)
            except FileNotFoundError:
                pass


def enroll(root, project, user, created):
    # Called only on creation of the first owner membership. Missing markers
    # always mean manual entry, including upgrades and restored databases.
    try:
        save(*location(root, project, user, created), dict(step=1, state="active", revision=1))
    except OSError:
        pass  # A read-only parent must not prevent opening Studio.


def scope(db, store, actor):
    row = db.execute("SELECT created FROM members WHERE project=? AND user=?",
                     (actor["project"], actor["user"])).fetchone()
    if not row:
        raise PermissionError("空间权限已变化")
    return location(store.root, actor["project"], actor["user"], row[0])


def status(db, store, actor):
    try:
        return load(*scope(db, store, actor))
    except (OSError, ValueError):
        return None


def mount(app, store, admin):
    @app.post("/v1/studio/guide")
    def update(p: Checkpoint, c=Depends(admin)):
        if not c["private"]:
            raise PermissionError("需要私人管理授权")
        if p.state == "done" and p.step != len(STEPS):
            raise ValueError("请从最后一步完成引导")
        # Serialize writers with the membership transaction, including other tabs.
        with store.db(True) as db:
            require_reader(db, c)
            path = scope(db, store, c)
            try:
                old = load(*path)
                if p.revision != (old or {}).get("revision", 0):
                    raise ValueError("引导进度已变化，请刷新后继续")
                result = dict(step=p.step, state=p.state, revision=p.revision+1)
                save(*path, result)
            except OSError as exc:
                raise ValueError("未能保存进度，请检查引导目录写入权限") from exc
            return result
