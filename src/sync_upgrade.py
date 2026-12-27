"""Update existing Memory Sync code from this trusted release, never from a reply.

The frontend must obtain confirmation for the exact version first. No tokens,
pairing files, pending databases, local settings or service restarts are needed.
"""
import argparse
import ast
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import stat
import tempfile

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent if SRC.name == "src" else SRC


def version(file):
    tree = ast.parse(file.read_text())
    return next(ast.literal_eval(item.value) for item in tree.body if isinstance(item, ast.Assign)
                and getattr(item.targets[0], "id", None) == "VERSION")


def rank(value):
    import re
    parts = re.fullmatch(r"(\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:-beta\.(\d{1,5}))?", value)
    if not parts:
        raise ValueError("Unknown version")
    return tuple(100000 if v is None else int(v) for v in parts.groups())


def trusted(path):
    if (path.resolve() != path or not path.is_dir() or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o022):
        raise ValueError("Use an owned installation without links or shared write access")


def plan(kind, dest):
    trusted(dest)
    if kind == "codex":
        src, marker = SRC / "adapters", "codex_hook.py"
        pairs = [(src / marker, dest / marker)]
        src, dest = src / "eternityx", dest / "eternityx"
        trusted(dest)
        marker = "client.py"
    elif kind == "hermes":
        src, marker, pairs = SRC / "adapters/eternityx", "provider.py", []
    else:
        src, marker, pairs = ROOT / "plugins/hermes/etxm", "connection.py", []
    if not (dest / marker).is_file() or not (dest / "__init__.py").is_file():
        raise ValueError("Missing installation or incorrect plugin type")
    if (src / "queue_crypto.py").exists() != (dest / "queue_crypto.py").exists():
        raise ValueError("Use the matching distribution for this installation")
    if kind != "sdk" and (dest / "connection.py").exists():
        raise ValueError("SDK plugin needs --sdk")
    for name in ("sync_version.py", "client.py", "provider.py", "connection.py",
                 "plugin.yaml", "__init__.py", "learning.py", "checkout.py", "delivery.py",
                 "activity.py", "ask.py", "diagnostics.py", "draft_context.py", "drafts.py",
                 "evidence.py", "images.py", "project.py", "provenance.py", "turn_consent.py",
                 "queue_crypto.py"):
        if (src / name).is_file() and (name == "sync_version.py" or (dest / name).is_file()):
            pairs.append((src / name, dest / name))
    return dest, pairs


def atomic(path, data, mode):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(fd, mode)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def upgrade(targets, confirm):
    release = version(SRC / "adapters/eternityx/sync_version.py")
    if confirm != release or not targets:
        raise ValueError("Confirm the exact installed release source and select a client")
    with ExitStack() as locks:
        changes = {}
        for kind, path in targets:
            folder, files = plan(kind, Path(path).expanduser().absolute())
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            locks.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if (folder / ".eternityx-updating").exists():
                raise ValueError("Installation is already being updated")
            installed = folder / "sync_version.py"
            if installed.is_symlink() or (installed.exists() and rank(version(installed)) > rank(confirm)):
                raise ValueError("Refusing a link or downgrade")
            for source, target in files:
                if source.resolve() != source or target.is_symlink():
                    raise ValueError("Refusing a link")
                data = source.read_bytes()
                if source.suffix == ".py":
                    compile(data, source.name, "exec")
                if source.name == "sync_version.py" and version(source) != confirm:
                    raise ValueError("Release component version mismatch")
                old, mode = None, 0o600
                if target.exists():
                    info = target.lstat()
                    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                            or info.st_mode & 0o022):
                        raise ValueError("Unsafe installed file")
                    old, mode = target.read_bytes(), stat.S_IMODE(info.st_mode)
                if old != data:
                    changes[target] = old, data, mode
        if not changes:
            return 0
        backup = Path(tempfile.mkdtemp(prefix=".etxm-code-", dir=Path.home()))
        changed = []
        try:
            for i, (path, (old, data, mode)) in enumerate(changes.items()):
                if (path.read_bytes() if path.exists() else None) != old:
                    raise ValueError("Concurrent code change")
                if old is not None:
                    atomic(backup / str(i), old, 0o600)
                with (backup / "paths").open("a") as log:
                    print(i, "new" if old is None else "old", path, file=log)
                atomic(path, data, mode)
                changed.append(path)
                if path.read_bytes() != data:
                    raise ValueError("Write verification failed")
        except BaseException:
            for path in reversed(changed):
                old, data, mode = changes[path]
                if path.read_bytes() == data:
                    if old is None:
                        path.unlink()
                    else:
                        atomic(path, old, mode)
            raise
        print("Code backup:", backup)
        return len(changes)


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--confirm", required=True, metavar="VERSION")
    p.add_argument("--codex", metavar="INSTALLED_ADAPTERS_DIRECTORY")
    p.add_argument("--hermes", metavar="INSTALLED_PROVIDER_DIRECTORY")
    p.add_argument("--sdk", metavar="INSTALLED_HERMES_SDK_DIRECTORY")
    args = p.parse_args()
    try:
        n = upgrade([(k, v) for k, v in vars(args).items() if k != "confirm" and v], args.confirm)
    except BlockingIOError:
        p.error("Client busy. Retry after the host releases its plugin lock.")
    print("EternityX Memory Sync", args.confirm, "updated files:", n)
