"""Hub writer lease (hub-first Phase 3). Soft lease, shared by all servers.

One machine holds the hub WRITER lease at a time (``vault/lease.json``).
Semantics are deliberately soft:

* readers never need the lease;
* a live foreign lease puts this process in read-only mode (hub shadows
  and uploads are skipped, local work proceeds) and the UI warns;
* only an explicit takeover (Workspace UI) steals a live lease;
* a stale lease (no heartbeat within STALE_AFTER_S) may be acquired.

Heartbeat: holders refresh every HEARTBEAT_INTERVAL_S (20 s, inside the
15-30 s band). Best-effort file protocol, never raises out of the
monitor thread; rclone-synced copies converge because writers stamp
host + heartbeat and readers honor the freshest live holder.
"""
import json
import os
import socket
import threading
import time
from pathlib import Path

LEASE_NAME = "lease.json"
HEARTBEAT_INTERVAL_S = 20.0
STALE_AFTER_S = 90.0

assert 15.0 <= HEARTBEAT_INTERVAL_S <= 30.0, "heartbeat must stay 15-30s"

_mode_lock = threading.Lock()
_read_only = False


def set_read_only(ro):
    """Set this process's hub-write mode (True = skip hub shadows/uploads)."""
    global _read_only
    with _mode_lock:
        _read_only = bool(ro)


def writes_allowed():
    """True unless a live foreign lease put this process in read-only mode."""
    with _mode_lock:
        return not _read_only


def local_host():
    try:
        return socket.gethostname() or "unknown-host"
    except Exception:
        return "unknown-host"


def local_holder(app):
    now = time.time()
    try:
        pid = os.getpid()
    except Exception:
        pid = 0
    return {"host": local_host(), "app": str(app or "unknown"),
            "pid": pid, "since": now, "heartbeat": now}


def lease_path(hub_root):
    try:
        if hub_root:
            return Path(hub_root) / "vault" / LEASE_NAME
    except Exception:
        pass
    return None


def read_lease(hub_root):
    """Current lease dict, or {} when absent/unreadable (never raises)."""
    try:
        p = lease_path(hub_root)
        if p and p.exists():
            with open(str(p), "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("host"):
                return data
    except Exception:
        pass
    return {}


def heartbeat_age_s(lease, now=None):
    try:
        return max(0.0, (now if now is not None else time.time())
                   - float(lease.get("heartbeat") or 0))
    except Exception:
        return float("inf")


def holder_live(lease, now=None):
    """A lease is live when it carries a host and a fresh heartbeat."""
    try:
        if not lease or not lease.get("host"):
            return False
        return heartbeat_age_s(lease, now) <= STALE_AFTER_S
    except Exception:
        return False


def _is_us(lease, holder):
    try:
        return bool(lease and holder
                    and str(lease.get("host")) == str(holder.get("host")))
    except Exception:
        return False


def _write_lease_file(path, payload):
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp, str(path))


def acquire(hub_root, holder, force=False):
    """Claim (or refresh) the writer lease. Never raises; bool result.

    Creates the file exclusively when absent. Refreshes when we already
    hold it (same host). Takes a stale lease. Takes a live foreign lease
    only with force=True (explicit takeover).
    """
    try:
        p = lease_path(hub_root)
        if not p or not holder or not holder.get("host"):
            return False
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        now = time.time()
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                payload = dict(holder)
                payload["heartbeat"] = now
                if not payload.get("since"):
                    payload["since"] = now
                os.write(fd, json.dumps(payload, indent=2).encode("utf-8"))
            finally:
                os.close(fd)
            return True
        except FileExistsError:
            pass
        except Exception:
            pass
        cur = read_lease(hub_root)
        if _is_us(cur, holder):
            payload = dict(cur)
            payload["heartbeat"] = now
            try:
                _write_lease_file(p, payload)
            except Exception:
                return False
            return True
        if force or not holder_live(cur, now):
            payload = dict(holder)
            payload["since"] = now
            payload["heartbeat"] = now
            payload["took_over_from"] = cur.get("host") if cur else None
            try:
                _write_lease_file(p, payload)
            except Exception:
                return False
            return True
        return False
    except Exception:
        return False


def refresh(hub_root, holder):
    """Heartbeat refresh; only when we hold the lease. Never raises."""
    try:
        cur = read_lease(hub_root)
        if not _is_us(cur, holder):
            return False
        p = lease_path(hub_root)
        payload = dict(cur)
        payload["heartbeat"] = time.time()
        _write_lease_file(p, payload)
        return True
    except Exception:
        return False


def release(hub_root, holder):
    """Give up the lease; only when we hold it. Never raises."""
    try:
        if _is_us(read_lease(hub_root), holder):
            p = lease_path(hub_root)
            try:
                if p and p.exists():
                    p.unlink()
            except Exception:
                pass
            return True
        return False
    except Exception:
        return False


def monitor_once(hub_root, app, holder=None):
    """One acquire-or-observe tick. Returns True when we may write."""
    try:
        if not hub_root:
            set_read_only(False)
            return True
        holder = holder or local_holder(app)
        cur = read_lease(hub_root)
        if not cur or not holder_live(cur) or _is_us(cur, holder):
            if acquire(hub_root, holder):
                set_read_only(False)
                return True
            cur = read_lease(hub_root)
            if _is_us(cur, holder):
                set_read_only(False)
                return True
        set_read_only(True)
        return False
    except Exception:
        return writes_allowed()


def start_monitor(hub_root, app, interval=HEARTBEAT_INTERVAL_S, stop=None):
    """Daemon heartbeat thread (hub-first Phase 3 heartbeat, 15-30 s).

    Claims the lease when free/stale, refreshes while held, drops to
    read-only while a live foreign holder owns it. Never raises.
    """
    def _loop():
        holder = local_holder(app)
        while True:
            try:
                if stop is not None and stop.is_set():
                    return
            except Exception:
                return
            try:
                monitor_once(hub_root, app, holder)
            except Exception:
                pass
            try:
                total = max(1.0, float(interval))
                slices = max(1, int(total / 0.5))
                for _ in range(slices):
                    if stop is not None and stop.is_set():
                        return
                    time.sleep(total / slices)
            except Exception:
                return

    t = threading.Thread(target=_loop, daemon=True,
                         name=f"hub-lease-{app}")
    t.start()
    return t
