"""Offline publisher. Sign only a reviewed, clean checkout into a separate inbox."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def publish(dest, key, channel, base, notes, migration):
    def git(*args):
        return subprocess.check_output(["git", *args])
    if git("status","--porcelain") or not re.fullmatch("[a-f0-9]{7,40}", base) or len(notes)>600:
        raise ValueError("check release base, notes and working tree")
    if (channel == "private") != Path("preview.py").is_file():
        raise ValueError("wrong distribution")
    signer = Ed25519PrivateKey.from_private_bytes(key.read_bytes())
    version = git("rev-parse","--short","HEAD").decode().strip()
    raw = git("archive","--format=zip","HEAD")
    digest = hashlib.sha256(raw).hexdigest()
    payload = json.dumps(dict(channel=channel, base=base, version=version, serial=time.time_ns(),
                              sha256=digest, notes=notes, migration=migration), ensure_ascii=False).encode()
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    packet = dict(payload=payload.decode(), signature=signer.sign(payload).hex())
    for name, content in [(digest+".zip",raw), ("manifest.json",json.dumps(packet).encode())]:
        with tempfile.NamedTemporaryFile(dir=dest, delete=False) as f:
            f.write(content)
        os.replace(f.name, dest/name)
    print(version, digest)


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dest",type=Path)
    p.add_argument("key",type=Path)
    p.add_argument("channel",choices=("private","stable","beta"))
    p.add_argument("base")
    p.add_argument("notes")
    p.add_argument("--migration", action="store_true")
    publish(**vars(p.parse_args()))
