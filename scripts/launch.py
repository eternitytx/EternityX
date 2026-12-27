"""Run the local macOS service in the foreground and open the matching Studio."""
from __future__ import annotations

import fcntl
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

import prepare_model
from studio import healthy, PORT, ROOT, studio


class Process:
    def __init__(self, root, lock, instance):
        self.root, self.lock, self.instance = root, lock, instance
        self.child = None

    def stop(self):
        if self.child is not None and self.child.poll() is None:
            self.child.terminate()
            self.child.wait(timeout=45)

    def start(self):
        main = (self.root/"current/src/eternityx.py").resolve()
        self.child = subprocess.Popen([sys.executable, "-B", str(main), "serve"],
                                      pass_fds=(self.lock.fileno(),))
        for _ in range(240):
            if self.child.poll() is not None:
                break
            if healthy(self.instance):
                return
            time.sleep(0.25)
        raise RuntimeError("服务未能启动")

    def verify(self):
        if self.child.poll() is not None or not healthy(self.instance):
            raise RuntimeError("服务未通过检查")


def main():
    os.umask(0o077)
    profile = Path(os.environ["ETERNITYX_PROFILE"])
    if not 1024 <= PORT <= 65535:
        raise SystemExit("端口需要在 1024 到 65535 之间。")
    with (profile / "startup.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            instance = lock.read().strip()
            if instance and healthy(instance):
                os.environ["ETERNITYX_INSTANCE"] = instance
                studio(launch=True)
                return
            raise SystemExit("此资料目录正在使用中，请查看首次启动的终端窗口。")
        instance = secrets.token_hex(16)
        os.environ["ETERNITYX_INSTANCE"] = instance
        lock.truncate(0)
        lock.write(instance)
        lock.flush()
        prepare_model.main()
        print("启动 EternityX，按 Control-C 停止。", flush=True)
        root = (profile/"EternityX").resolve()
        if Path(os.environ.get("ETXM_HOME", os.environ["ETERNITYX_HOME"])).resolve() != root/"data":
            raise SystemExit("请核对启动器的资料目录。")
        os.environ["ETXM_MANAGED_ROOT"] = str(root)
        sys.path.insert(0, str(ROOT))
        from server_update import Supervisor, point
        releases = root/"releases"
        releases.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not (root/"current").is_symlink():
            if (root/"current").exists():
                raise SystemExit("更新目录已被使用")
            base = hashlib.sha256((ROOT/"eternityx.py").read_bytes()).hexdigest()[:12]
            (releases/base).symlink_to(ROOT.parent)
            point(root, base)
        service = Process(root, lock, instance)
        updater = Supervisor(root, service)
        try:
            if updater.journal.exists():
                updater.recover()
            else:
                service.start()
            studio(launch=True)
            while service.child.poll() is None:
                try:
                    updater.tick()
                except Exception:
                    if updater.journal.exists() or service.child.poll() is not None:
                        raise
                    print("更新未完成，请查看 Studio 更新状态。", flush=True)
                try:
                    service.child.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    pass
            sys.exit(service.child.returncode)
        except KeyboardInterrupt:
            print("\n正在停止 EternityX。")
        finally:
            service.stop()


if __name__ == "__main__":
    main()
