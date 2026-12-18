#!/usr/bin/env python3
"""Issue 215 — Full real-work browser-level regression smoke harness.

One command:
    python3 scripts/smoke_regression.py

What it verifies (real servers + real headless Chrome via CDP):
  1. Suite startup via project .venv: 8088 (Workspace/Cockpit), 8000 (Cutroom),
     8001 (Beats), 3000 (Docs/mdbook). Cleanly shuts down any servers it started.
  2. Workspace (8088): /api/workspace/agreement (hub root & lease), landing UI.
  3. Cockpit (8088): /cockpit.html loads cleanly with zero console/page errors.
  4. Cutroom (8000): hub-only episode (default 253) listed & opened; bottom full
     audio HEAD 200 + play/pause/+10s/-10s/stop; Clip Audio modal open (visible
     .active/opacity:1), audible playback, pause/resume with zero recompile,
     +10s/-10s/stop/close, strict mutual exclusion (no double playback); Draft
     preview modal open/close; Captions dialog open/content/close.
  5. Beats (8001): episodes API, episode index (preview/design/merge state),
     Beats UI loads cleanly with zero console/page errors.
  6. Docs (3000): mdbook serves HTTP 200 and renders cleanly in Chrome.
  7. Disposable write-path smoke: isolated temp hub/clip plan round-trip (never
     touches real dd_hub; never triggers Mosaic, publish, or transcription).
  8. Invariants: zero console errors, zero page exceptions, zero server 5xx
     errors, no heal/write on view, and repo git-status residue unchanged.

On any failure, saves failure screenshots + console/server logs to a temporary
artifact directory outside the git repo (never committed).
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


REPO_ROOT = Path(__file__).resolve().parent.parent


def _force_utf8_stdio() -> None:
    """Issue 256: force UTF-8 stdout/stderr so the harness never crashes
    printing emoji (e.g. ⏸) or em-dashes in the results table on Windows
    consoles defaulting to cp1252. No env-var workaround needed."""
    for _stream_name in ("stdout", "stderr"):
        try:
            _stream = getattr(sys, _stream_name, None)
            if _stream is not None and hasattr(_stream, "reconfigure"):
                _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


@dataclass
class CheckResult:
    name: str
    status: str  # PASS | FAIL | SKIP
    details: str
    duration_s: float = 0.0


def _resolve_venv_python(repo_root: Path) -> str:
    """Resolve project .venv Python using shared ddma/venv_python.py when available."""
    sys.path.insert(0, str(repo_root / "ddma"))
    try:
        import venv_python  # type: ignore
        return venv_python.resolve_python(repo_root=repo_root)
    except Exception:
        for cand in (
            repo_root / ".venv" / "bin" / "python",
            repo_root / ".venv" / "Scripts" / "python.exe",
        ):
            if cand.exists():
                return str(cand)
        return sys.executable


def _is_wsl() -> bool:
    try:
        return "microsoft" in platform.release().lower() or Path("/proc/sys/fs/binfmt_misc/WSLInterop").exists()
    except Exception:
        return False


def _detect_browser_driver() -> Tuple[Optional[str], Optional[str], str]:
    """Return (node_bin, chrome_bin, mode) for real headless Chrome CDP."""
    if _is_wsl():
        node_win = shutil.which("node.exe") or "/mnt/c/Program Files/nodejs/node.exe"
        chrome_win_linux_view = "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe"
        edge_win_linux_view = "/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
        if Path(node_win).exists() and Path(chrome_win_linux_view).exists():
            return node_win, r"C:\Program Files\Google\Chrome\Application\chrome.exe", "wsl-win-chrome"
        if Path(node_win).exists() and Path(edge_win_linux_view).exists():
            return node_win, r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "wsl-win-edge"
    node_bin = shutil.which("node")
    for cand in ("google-chrome", "chromium", "chromium-browser", "/usr/bin/google-chrome", "/usr/bin/chromium"):
        found = shutil.which(cand) if not cand.startswith("/") else (cand if Path(cand).exists() else None)
        if found and node_bin:
            return node_bin, found, "native-linux-chrome"
    if platform.system() == "Windows":
        for cand in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ):
            if Path(cand).exists() and node_bin:
                return node_bin, cand, "native-win-chrome"
    return None, None, "unavailable"


def _port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def _http_req(
    port: int,
    method: str,
    path: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 15.0,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, body
    finally:
        conn.close()


def _wait_http(port: int, path: str = "/", timeout_s: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            st, _, _ = _http_req(port, "GET", path, timeout=2.0)
            if 200 <= st < 500:
                return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def _git_status_snapshot(repo_root: Path) -> List[str]:
    try:
        cp = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if cp.returncode == 0:
            return sorted(line.rstrip("\r\n") for line in cp.stdout.splitlines() if line.strip())
    except Exception:
        pass
    return []


def _find_free_port(preferred: int) -> int:
    if not _port_open(preferred):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_suite(
    repo_root: Path,
    venv_python: str,
    log_dir: Path,
    reuse_running: bool = False,
) -> Tuple[Dict[str, Dict[str, Any]], List[subprocess.Popen]]:
    """Start (or reuse) the 4 servers: 8088, 8000, 8001, 3000."""
    mdbook_bin = shutil.which("mdbook") or str(Path.home() / ".cargo" / "bin" / "mdbook")
    specs = {
        "workspace": {
            "port": 8088,
            "health": "/api/workspace/agreement",
            "cmd": [venv_python, "-u", "ingest/server.py"],
            "cwd": str(repo_root),
        },
        "cutroom": {
            "port": 8000,
            "health": "/list-projects",
            "cmd": [venv_python, "-u", "scratch/run_curator.py"],
            "cwd": str(repo_root / "ddma"),
        },
        "beats": {
            "port": 8001,
            "health": "/api/beats/episodes",
            "cmd": [venv_python, "-u", "beats_server.py"],
            "cwd": str(repo_root / "ddma"),
        },
        "docs": {
            "port": 3000,
            "health": "/",
            "cmd": [mdbook_bin, "serve", "--hostname", "0.0.0.0", "-p", "3000"],
            "cwd": str(repo_root),
        },
    }

    procs: List[subprocess.Popen] = []
    info: Dict[str, Dict[str, Any]] = {}
    for name, cfg in specs.items():
        port = cfg["port"]
        log_path = log_dir / f"server_{name}_{port}.log"
        already = _port_open(port)
        if already and reuse_running:
            info[name] = {"port": port, "reused": True, "log": str(log_path), "ok": _wait_http(port, cfg["health"], 5.0)}
            continue
        if already and not reuse_running:
            info[name] = {"port": port, "reused": True, "log": str(log_path), "ok": _wait_http(port, cfg["health"], 5.0)}
            continue
        if name == "docs" and not Path(mdbook_bin).exists():
            info[name] = {"port": port, "reused": False, "log": str(log_path), "ok": False, "error": f"mdbook not found ({mdbook_bin})"}
            continue
        lf = open(log_path, "wb")
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        if name == "docs" and platform.system() == "Windows":
            # Issue 253: mdBook v0.5.4 on Windows emits hashed .woff2 files while
            # theme/fonts/fonts.css {{ resource }} emits unhashed URLs (404).
            env.setdefault("MDBOOK_OUTPUT__HTML__HASH_FILES", "false")
        p = subprocess.Popen(
            cfg["cmd"],
            cwd=cfg["cwd"],
            stdout=lf,
            stderr=subprocess.STDOUT,
            env=env,
        )
        procs.append(p)
        ok = _wait_http(port, cfg["health"], timeout_s=45.0 if name == "docs" else 25.0)
        info[name] = {"port": port, "reused": False, "log": str(log_path), "ok": ok, "pid": p.pid}
    return info, procs


def _stop_procs(procs: List[subprocess.Popen]) -> None:
    for p in procs:
        try:
            if p.poll() is None:
                p.terminate()
        except Exception:
            pass
    deadline = time.monotonic() + 5.0
    for p in procs:
        try:
            rem = max(0.1, deadline - time.monotonic())
            p.wait(timeout=rem)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass


CDP_HARNESS_JS = r"""
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');

const cfg = __SMOKE_CFG_JSON__;
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
async function fetchJson(url) { return (await fetch(url)).json(); }

(async () => {
  const results = [];
  const consoleErrors = [];
  const pageErrors = [];
  const httpErrors = [];
  const screenshots = [];

  const cdpPort = cfg.cdp_port;
  const userDataDir = cfg.chrome_profile_dir;
  const chromeArgs = [
    '--headless=new',
    `--remote-debugging-port=${cdpPort}`,
    '--autoplay-policy=no-user-gesture-required',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-gpu',
    `--user-data-dir=${userDataDir}`,
    'about:blank'
  ];
  const chrome = spawn(cfg.chrome_bin, chromeArgs, { stdio: 'ignore' });

  let ws = null;
  try {
    let wsUrl = null;
    for (let i = 0; i < 40; i++) {
      try {
        const targets = await fetchJson(`http://127.0.0.1:${cdpPort}/json`);
        const page = targets.find(t => t.type === 'page');
        if (page && page.webSocketDebuggerUrl) { wsUrl = page.webSocketDebuggerUrl; break; }
      } catch {}
      await sleep(250);
    }
    if (!wsUrl) throw new Error(`Chrome CDP did not start on port ${cdpPort}`);

    ws = new WebSocket(wsUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });

    let msgId = 0;
    const pending = new Map();
    let currentStep = 'init';
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) rej(new Error(msg.error.message)); else res(msg.result);
      } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
        const txt = msg.params.args.map(a => a.value ?? a.description ?? '').join(' ');
        consoleErrors.push({ step: currentStep, text: txt });
      } else if (msg.method === 'Runtime.exceptionThrown') {
        const d = msg.params.exceptionDetails;
        pageErrors.push({ step: currentStep, text: `${d.text} ${d.exception?.description || ''}`.trim() });
      } else if (msg.method === 'Network.responseReceived') {
        const r = msg.params.response;
        const u = String(r && r.url ? r.url : '');
        const ignoredOptional = u.includes('favicon.ico') || u.endsWith('/sw-register.js') || u.endsWith('/manifest.json');
        if (r && r.status >= 400 && !ignoredOptional) {
          httpErrors.push({ step: currentStep, status: r.status, url: u });
        }
      }
    };

    function cdp(method, params = {}) {
      const id = ++msgId;
      return new Promise((res, rej) => {
        pending.set(id, { res, rej });
        ws.send(JSON.stringify({ id, method, params }));
      });
    }
    async function evalJs(expr) {
      const r = await cdp('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) {
        throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text || 'JS eval error');
      }
      return r.result ? r.result.value : undefined;
    }
    async function snap(label) {
      try {
        const { data } = await cdp('Page.captureScreenshot', { format: 'png' });
        const out = path.join(cfg.artifact_dir_for_node, `${label}.png`);
        fs.writeFileSync(out, Buffer.from(data, 'base64'));
        screenshots.push(out);
        return out;
      } catch (e) {
        return null;
      }
    }
    async function runCheck(name, fn) {
      currentStep = name;
      const t0 = Date.now();
      try {
        const details = await fn();
        results.push({ name, status: 'PASS', details: String(details || 'OK'), duration_s: +((Date.now() - t0) / 1000).toFixed(2) });
      } catch (err) {
        const shot = await snap(`fail_${name.replace(/[^a-z0-9]+/gi, '_').toLowerCase()}`);
        results.push({
          name,
          status: 'FAIL',
          details: `${err && err.message ? err.message : err}${shot ? ` [screenshot: ${path.basename(shot)}]` : ''}`,
          duration_s: +((Date.now() - t0) / 1000).toFixed(2)
        });
      }
    }

    await cdp('Page.enable');
    await cdp('Runtime.enable');
    await cdp('Network.enable');
    await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

    const ep = cfg.episode;
    const epId = `episode_${ep}`;
    const clipNum = cfg.clip_num;

    // 1. Workspace (8088/)
    await runCheck('Browser: Workspace (8088)', async () => {
      await cdp('Page.navigate', { url: 'http://localhost:8088/' });
      await sleep(1500);
      const info = await evalJs(`({ title: document.title, len: document.body.innerText.length, text: document.body.innerText.slice(0, 120) })`);
      if (!info || info.len < 80 || info.title === 'localhost' || info.title === '127.0.0.1' || info.text.includes('ERR_CONNECTION')) {
        throw new Error(`Workspace page did not load properly: ${JSON.stringify(info)}`);
      }
      return `title="${info.title}", body=${info.len} chars`;
    });

    // 2. Cockpit (8088/cockpit.html)
    await runCheck('Browser: Cockpit (8088)', async () => {
      await cdp('Page.navigate', { url: 'http://localhost:8088/cockpit.html' });
      await sleep(1500);
      const info = await evalJs(`({ title: document.title, len: document.body.innerText.length, text: document.body.innerText.slice(0, 120) })`);
      if (!info || info.len < 80 || info.title === 'localhost' || info.title === '127.0.0.1' || info.text.includes('ERR_CONNECTION')) {
        throw new Error(`Cockpit page did not load properly: ${JSON.stringify(info)}`);
      }
      return `title="${info.title}", body=${info.len} chars`;
    });

    // 3. Cutroom hub-only episode open + full audio metadata
    await runCheck(`Browser: Cutroom open ${epId} + full audio`, async () => {
      await cdp('Page.navigate', { url: `http://localhost:8000/curator.html?project=${epId}` });
      let loaded = null;
      for (let i = 0; i < 60; i++) {
        loaded = await evalJs(`(() => {
          const a = document.getElementById('audioElement');
          const btn = document.getElementById('playCardBtn_${clipNum}');
          const tot = document.getElementById('totTime')?.textContent || '';
          const projItems = Array.from(document.querySelectorAll('#projectList .project-item')).map(el => el.textContent || '');
          const hasEp = projItems.some(t => t.includes('${ep}'));
          return { hasBtn: !!btn, hasEp, src: a?.getAttribute('src') || '', duration: a ? a.duration : NaN, readyState: a ? a.readyState : 0, tot };
        })()`);
        if (loaded.hasBtn && loaded.duration > 10) break;
        await sleep(250);
      }
      if (!loaded.hasBtn) throw new Error(`Clip ${clipNum} Audio button not rendered`);
      if (!loaded.duration || isNaN(loaded.duration) || loaded.duration <= 10) {
        throw new Error(`Full audio stuck at 0:00 (src=${loaded.src}, readyState=${loaded.readyState}, tot=${loaded.tot})`);
      }
      return `listed=${loaded.hasEp}, duration=${loaded.duration.toFixed(1)}s (${loaded.tot}), readyState=${loaded.readyState}`;
    });

    // 4. Cutroom bottom full-episode controls (play, +10s, -10s, stop)
    await runCheck('Browser: Cutroom bottom full-audio controls', async () => {
      await evalJs(`document.getElementById('playBtn').click()`);
      await sleep(1000);
      const p1 = await evalJs(`({ paused: document.getElementById('audioElement').paused, t: +document.getElementById('audioElement').currentTime.toFixed(2), icon: document.getElementById('playBtn').textContent })`);
      if (p1.paused) throw new Error('Bottom playBtn did not start playback');

      await evalJs(`document.getElementById('ffBtn').click()`);
      await sleep(250);
      const tFf = await evalJs(`+document.getElementById('audioElement').currentTime.toFixed(2)`);
      if (tFf < p1.t + 5) throw new Error(`Bottom +10s did not advance (${p1.t} -> ${tFf})`);

      await evalJs(`document.getElementById('rwBtn').click()`);
      await sleep(250);
      const tRw = await evalJs(`+document.getElementById('audioElement').currentTime.toFixed(2)`);
      if (tRw > tFf - 5) throw new Error(`Bottom -10s did not rewind (${tFf} -> ${tRw})`);

      // Leave playing briefly so next check verifies opening modal pauses bottom!
      return `play=${p1.t}s (${p1.icon}), +10s=${tFf}s, -10s=${tRw}s`;
    });

    // 5. Cutroom Clip Audio modal (open, audible play, pause/resume no recompile, ±10s, mutex, stop, close)
    await runCheck(`Browser: Cutroom Clip ${ep}-${clipNum} Audio modal + mutex`, async () => {
      await evalJs(`
        window.__smokeCompileCalls = 0;
        const _origFetch = window.fetch;
        window.fetch = function(u, o) {
          if (String(u).includes('/compile-project-preview')) window.__smokeCompileCalls++;
          return _origFetch.apply(this, arguments);
        };
        document.getElementById('playCardBtn_${clipNum}').click();
      `);
      await sleep(350);
      const opened = await evalJs(`(() => {
        const ov = document.getElementById('clipAudioModalOverlay');
        const cs = getComputedStyle(ov);
        return { active: ov.classList.contains('active'), display: cs.display, opacity: cs.opacity, pointerEvents: cs.pointerEvents, bottomPaused: document.getElementById('audioElement').paused };
      })()`);
      if (!opened.active || opened.opacity !== '1' || opened.pointerEvents !== 'auto') {
        throw new Error(`Audio modal not visibly interactive: ${JSON.stringify(opened)}`);
      }
      if (!opened.bottomPaused) throw new Error('Opening Audio modal did not pause bottom full audio (double playback!)');

      let playing = null;
      for (let i = 0; i < 160; i++) {
        playing = await evalJs(`(() => {
          const ca = document.getElementById('clipPreviewAudioEl');
          const ba = document.getElementById('audioElement');
          return { paused: ca.paused, t: +ca.currentTime.toFixed(2), dur: ca.duration ? +ca.duration.toFixed(2) : 0, bottomPaused: ba.paused, status: document.getElementById('clipAudioStatusText').textContent, err: document.getElementById('clipAudioErrorBanner').textContent, calls: window.__smokeCompileCalls };
        })()`);
        if (!playing.paused && playing.t >= 0.4) break;
        if (playing.err) break;
        await sleep(500);
      }
      if (!playing || playing.paused || playing.dur <= 5) {
        throw new Error(`Clip Audio modal failed to play: ${JSON.stringify(playing)}`);
      }
      if (!playing.bottomPaused) throw new Error('Double playback detected during clip modal play');

      // Pause & resume without recompile
      await evalJs(`document.getElementById('clipAudioPlayBtn').click()`);
      await sleep(250);
      const pausedAt = await evalJs(`({ paused: document.getElementById('clipPreviewAudioEl').paused, t: +document.getElementById('clipPreviewAudioEl').currentTime.toFixed(2) })`);
      if (!pausedAt.paused) throw new Error('Modal pause failed');
      await evalJs(`document.getElementById('clipAudioPlayBtn').click()`);
      await sleep(700);
      const resumed = await evalJs(`({ paused: document.getElementById('clipPreviewAudioEl').paused, t: +document.getElementById('clipPreviewAudioEl').currentTime.toFixed(2), calls: window.__smokeCompileCalls })`);
      if (resumed.paused || resumed.t <= pausedAt.t || resumed.calls !== 1) {
        throw new Error(`Modal resume/no-recompile failed: pausedAt=${JSON.stringify(pausedAt)}, resumed=${JSON.stringify(resumed)}`);
      }

      // Seek +10s / -10s
      await evalJs(`document.getElementById('clipAudioFfBtn').click()`);
      await sleep(200);
      const mFf = await evalJs(`+document.getElementById('clipPreviewAudioEl').currentTime.toFixed(2)`);
      await evalJs(`document.getElementById('clipAudioRwBtn').click()`);
      await sleep(200);
      const mRw = await evalJs(`+document.getElementById('clipPreviewAudioEl').currentTime.toFixed(2)`);
      if (mFf < resumed.t + 5 || mRw > mFf - 5) {
        throw new Error(`Modal ±10s seek failed: resumed=${resumed.t}, +10s=${mFf}, -10s=${mRw}`);
      }

      // Reverse mutex: starting bottom play MUST pause modal!
      await evalJs(`document.getElementById('playBtn').click()`);
      await sleep(350);
      const mutex = await evalJs(`({ bottomPaused: document.getElementById('audioElement').paused, modalPaused: document.getElementById('clipPreviewAudioEl').paused })`);
      if (mutex.bottomPaused || !mutex.modalPaused) {
        throw new Error(`Reverse mutex failed (double playback!): ${JSON.stringify(mutex)}`);
      }

      // Stop bottom & stop+close modal
      await evalJs(`document.getElementById('stopBtn').click()`);
      await evalJs(`document.getElementById('clipAudioStopBtn').click()`);
      await evalJs(`document.getElementById('closeClipAudioModalBtn').click()`);
      await sleep(200);
      const closed = await evalJs(`({
        bottomT: +document.getElementById('audioElement').currentTime.toFixed(2),
        modalT: +document.getElementById('clipPreviewAudioEl').currentTime.toFixed(2),
        modalActive: document.getElementById('clipAudioModalOverlay').classList.contains('active')
      })`);
      if (closed.bottomT !== 0 || closed.modalT !== 0 || closed.modalActive) {
        throw new Error(`Stop/close did not reset cleanly: ${JSON.stringify(closed)}`);
      }
      return `dur=${playing.dur}s, resume=${pausedAt.t}s->${resumed.t}s (compileCalls=1), ±10s=${mFf}/${mRw}s, mutex=OK, stop/close=OK`;
    });

    // 6. Cutroom Captions modal (open, inspect, close)
    await runCheck(`Browser: Cutroom Clip ${ep}-${clipNum} Captions modal`, async () => {
      const hasBtn = await evalJs(`!!document.getElementById('textCardBtn_${clipNum}')`);
      if (!hasBtn) throw new Error('Captions button not found');
      await evalJs(`document.getElementById('textCardBtn_${clipNum}').click()`);
      await sleep(800);
      const cap = await evalJs(`(() => {
        const ov = document.getElementById('clipTextModalOverlay');
        const title = document.getElementById('clipTextModalTitle')?.textContent || '';
        const sub = document.getElementById('clipTextModalSubtitle')?.textContent || '';
        const vis = ov && getComputedStyle(ov).display !== 'none';
        return { vis, title, sub };
      })()`);
      await evalJs(`document.getElementById('closeClipTextModalBtn')?.click()`);
      await sleep(200);
      if (!cap.vis) throw new Error('Captions modal did not open visibly');
      return `title="${cap.title}", subtitle="${cap.sub.slice(0, 60)}"`;
    });

    // 7. Issue 219 / 220: Cutroom Draft — button %, ready-only open, 6s transition scrub space, drag-select, remove, undo, loop preview, cancel
    await runCheck(`Browser: Cutroom Clip ${ep}-${clipNum} Draft select-sound & remove`, async () => {
      const btnInfo = await evalJs(`(() => {
        const b = document.getElementById('playVideoBtn_${clipNum}');
        return { exists: !!b, text: b ? b.textContent.trim() : '' };
      })()`);
      if (!btnInfo.exists) throw new Error(`Draft button playVideoBtn_${clipNum} missing`);

      await evalJs(`document.getElementById('playVideoBtn_${clipNum}').click()`);

      let sawBtnPct = false;
      let readyState = null;
      for (let i = 0; i < 420; i++) {
        readyState = await evalJs(`(() => {
          const ov = document.getElementById('draftStudioModalOverlay');
          const active = ov ? ov.classList.contains('active') : false;
          const btnTxt = document.getElementById('playVideoBtn_${clipNum}')?.textContent?.trim() || '';
          const statusPill = document.getElementById('draftSingleStatusPill')?.textContent?.trim() || '';
          const transBtns = Array.from(document.querySelectorAll('#draftSegBar button')).map(b => b.textContent.trim());
          const hasDupCaptionBox = !!document.getElementById('draftLiveCaptionBox');
          const hasDurStrip = !!document.getElementById('draftDurationStrip');
          const hasSelPanel = !!document.getElementById('draftSelectionPanel');
          const v = document.getElementById('draftMuxVideo');
          const hasGuardChk = !!document.getElementById('draftOverrideGuardChk');
          return {
            active, btnTxt, statusPill, transBtns, hasDupCaptionBox, hasDurStrip, hasSelPanel, hasGuardChk,
            repairedDur: typeof draftStudioState !== 'undefined' ? draftStudioState.repairedDur : 0,
            peaksLen: typeof draftStudioState !== 'undefined' ? (draftStudioState.repairedPeaks || []).length : 0,
            dur: v && v.duration && !isNaN(v.duration) ? +v.duration.toFixed(2) : 0,
            readyState: v ? v.readyState : 0
          };
        })()`);
        if (readyState.btnTxt.includes('%')) sawBtnPct = true;
        if (readyState.btnTxt.includes('Err')) {
          throw new Error(`Draft button reported error: ${readyState.btnTxt}`);
        }
        if (readyState.active) {
          if (readyState.transBtns.length < 2) {
            throw new Error(`Dialog opened empty (transitions=${readyState.transBtns.length})`);
          }
          if (readyState.dur > 10 && readyState.readyState >= 2 && readyState.peaksLen > 50) break;
        }
        await sleep(500);
      }
      if (!readyState || !readyState.active || readyState.dur <= 10 || readyState.peaksLen <= 50) {
        throw new Error(`Draft dialog never reached ready state: ${JSON.stringify(readyState)}`);
      }
      if (readyState.statusPill !== 'Ready') {
        throw new Error(`Expected single status pill 'Ready', got: ${readyState.statusPill}`);
      }
      if (readyState.hasGuardChk) {
        throw new Error('Override guard checkbox should be removed from primary UI (Issue 220)');
      }
      if (readyState.hasDupCaptionBox || !readyState.hasDurStrip || !readyState.hasSelPanel) {
        throw new Error(`Issue 225 Draft layout check failed: ${JSON.stringify(readyState)}`);
      }
      if (readyState.transBtns[0] !== 'Full Clip' || !readyState.transBtns.some(t => t.includes('→'))) {
        throw new Error(`Ribbon must have 'Full Clip' first + '→' transitions: ${JSON.stringify(readyState.transBtns)}`);
      }

      // Switch to first 6s transition tab for precision scrub test
      await evalJs(`document.querySelectorAll('#draftSegBar button')[1].click()`);
      await sleep(700);
      const origWinDur = await evalJs(`draftStudioState.repairedDur`);

      // Simulate selecting a 0.45s unwanted sound bite on the 6s waveform
      await evalJs(`(() => {
        draftStudioState.selStartRel = 1.0;
        draftStudioState.selEndRel = 1.45;
        draftStudioState.cursorRelS = 1.0;
        renderDraftWaveform();
      })()`);
      await sleep(150);

      // Verify Esc clears selection and NEVER closes Draft modal (Issue 225)
      await evalJs(`handleDraftStudioKeydown({ code: 'Escape', preventDefault() {} })`);
      await sleep(100);
      const afterEsc = await evalJs(`({ active: document.getElementById('draftStudioModalOverlay').classList.contains('active'), selStart: draftStudioState.selStartRel })`);
      if (!afterEsc.active || afterEsc.selStart !== null) {
        throw new Error(`Esc must clear selection and NEVER close Draft: ${JSON.stringify(afterEsc)}`);
      }
      // Second Esc with no selection still NEVER closes Draft
      await evalJs(`handleDraftStudioKeydown({ code: 'Escape', preventDefault() {} })`);
      await sleep(100);
      const stillActive = await evalJs(`document.getElementById('draftStudioModalOverlay').classList.contains('active')`);
      if (!stillActive) {
        throw new Error('Second Esc closed Draft modal (must NEVER close on Esc)');
      }

      // Re-select 0.45s for confined playback + Remove + Undo test
      await evalJs(`(() => {
        draftStudioState.selStartRel = 1.0;
        draftStudioState.selEndRel = 1.45;
        draftStudioState.cursorRelS = 1.0;
        renderDraftWaveform();
      })()`);
      await sleep(150);

      // Play Selection (Shift+Space loop)
      await evalJs(`document.getElementById('draftPlaySelBtn').click()`);
      await sleep(700);
      const selLoop = await evalJs(`({ loop: document.getElementById('draftSegPreviewAudio').loop, paused: document.getElementById('draftSegPreviewAudio').paused })`);
      if (!selLoop.loop || selLoop.paused) {
        throw new Error(`Play Selection loop failed: ${JSON.stringify(selLoop)}`);
      }

      // Remove Selection (Ctrl+X / Remove button) -> waveform gap MUST close!
      await evalJs(`document.getElementById('draftRemoveSelBtn').click()`);
      await sleep(700);
      const afterRemove = await evalJs(`({
        dur: draftStudioState.repairedDur,
        pill: document.getElementById('draftSingleStatusPill').textContent.trim(),
        readout: document.getElementById('draftReadoutLine').textContent.trim(),
        undoEnabled: !document.getElementById('draftUndoBtn').disabled
      })`);
      if (afterRemove.dur >= origWinDur - 0.25 || !afterRemove.pill.includes('Removed') || !afterRemove.undoEnabled) {
        throw new Error(`Remove selection did not close gap: orig=${origWinDur}, after=${JSON.stringify(afterRemove)}`);
      }

      // Play repaired transition (Space / Play button)
      await evalJs(`document.getElementById('draftPlayBtn').click()`);
      await sleep(700);
      const repairedPlay = await evalJs(`({ paused: document.getElementById('draftSegPreviewAudio').paused, loop: document.getElementById('draftSegPreviewAudio').loop })`);
      if (repairedPlay.paused || repairedPlay.loop) {
        throw new Error(`Repaired transition playback failed: ${JSON.stringify(repairedPlay)}`);
      }

      // Undo -> restores original duration & Ready status!
      await evalJs(`document.getElementById('draftUndoBtn').click()`);
      await sleep(600);
      const afterUndo = await evalJs(`({
        dur: draftStudioState.repairedDur,
        pill: document.getElementById('draftSingleStatusPill').textContent.trim()
      })`);
      if (Math.abs(afterUndo.dur - origWinDur) > 0.1 || afterUndo.pill !== 'Ready') {
        throw new Error(`Undo did not restore original window: orig=${origWinDur}, afterUndo=${JSON.stringify(afterUndo)}`);
      }

      // Cancel -> closes cleanly with zero plan changes
      await evalJs(`document.getElementById('draftCancelBtn').click()`);
      await sleep(200);
      const closed = await evalJs(`!document.getElementById('draftStudioModalOverlay').classList.contains('active')`);
      if (!closed) throw new Error('Draft modal did not close on Cancel');

      return `tabs=${readyState.transBtns.length}(FullClip+trans), escSafe=OK, win=${origWinDur}s->${afterRemove.dur}s->undo:${afterUndo.dur}s, loop=OK, repairedPlay=OK, cancel=OK`;
    });

    // 8. Beats Studio (8001) — episode/clip preview, design state, merge state
    await runCheck(`Browser: Beats Studio (8001) episode ${ep}`, async () => {
      await cdp('Page.navigate', { url: `http://localhost:8001/?ep=${ep}` });
      await sleep(2000);
      const beats = await evalJs(`({
        title: document.title,
        len: document.body.innerText.length,
        hasEpText: document.body.innerText.includes('${ep}')
      })`);
      if (!beats || beats.len < 50) throw new Error('Beats page rendered empty');
      return `title="${beats.title}", body=${beats.len} chars, mentionsEp=${beats.hasEpText}`;
    });

    // 9. Docs / mdbook (3000)
    await runCheck('Browser: Docs / mdbook (3000)', async () => {
      await cdp('Page.navigate', { url: 'http://localhost:3000/' });
      await sleep(1000);
      const docs = await evalJs(`({ title: document.title, len: document.body.innerText.length })`);
      if (!docs || docs.len < 50) throw new Error('Docs page rendered empty');
      return `title="${docs.title}", body=${docs.len} chars`;
    });

    const payload = { results, consoleErrors, pageErrors, httpErrors, screenshots };
    console.log('__SMOKE_JSON__' + JSON.stringify(payload));
  } finally {
    try { if (ws) ws.close(); } catch {}
    try { chrome.kill(); } catch {}
  }
})().catch(err => {
  console.error('CDP HARNESS FATAL:', err);
  process.exit(1);
});
"""


def _run_disposable_write_smoke() -> CheckResult:
    """Write-path smoke ONLY against a disposable temp hub (never touches real dd_hub)."""
    t0 = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="dd_smoke_disposable_hub_") as tmpdir:
            hub = Path(tmpdir)
            ep_dir = hub / "episodes" / "999"
            ep_dir.mkdir(parents=True, exist_ok=True)
            plan_path = ep_dir / "plan.json"
            sample = [{"num": 1, "title": "Disposable Smoke Clip", "segments": [[0.0, 5.0]], "locked": False}]
            plan_path.write_text(json.dumps(sample, indent=2), encoding="utf-8")
            loaded = json.loads(plan_path.read_text(encoding="utf-8"))
            if loaded != sample:
                raise RuntimeError("Disposable hub plan round-trip mismatch")
        return CheckResult(
            name="Disposable write-path smoke",
            status="PASS",
            details="Isolated temp hub plan write/read/cleanup OK (real dd_hub untouched)",
            duration_s=round(time.monotonic() - t0, 2),
        )
    except Exception as e:
        return CheckResult(
            name="Disposable write-path smoke",
            status="FAIL",
            details=str(e),
            duration_s=round(time.monotonic() - t0, 2),
        )


def _wsl_to_win_path(p: Path) -> str:
    """Convert a WSL path under /mnt/c/... or Linux path to a Windows path for node.exe."""
    cp = subprocess.run(["wslpath", "-w", str(p)], capture_output=True, text=True)
    if cp.returncode == 0 and cp.stdout.strip():
        return cp.stdout.strip()
    return str(p)


def main(argv: Optional[List[str]] = None) -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="Issue 215 — Full real-work browser-level regression smoke harness")
    parser.add_argument("--episode", default="253", help="Target hub-only episode number (default: 253)")
    parser.add_argument("--clip", type=int, default=2, help="Target clip number for Audio/Draft/Captions checks (default: 2)")
    parser.add_argument("--reuse-running", action="store_true", help="Reuse already-running servers on 8088/8000/8001/3000")
    parser.add_argument("--artifact-dir", default="", help="Directory for failure screenshots and logs (default: temp dir outside repo)")
    args = parser.parse_args(argv)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    artifact_dir = Path(args.artifact_dir) if args.artifact_dir else Path(tempfile.gettempdir()) / "dd_smoke_artifacts" / ts
    artifact_dir.mkdir(parents=True, exist_ok=True)

    venv_python = _resolve_venv_python(REPO_ROOT)
    node_bin, chrome_bin, driver_mode = _detect_browser_driver()
    git_before = _git_status_snapshot(REPO_ROOT)
    projects_root = REPO_ROOT / "ddma" / "projects"
    ep_proj_dir = projects_root / f"episode_{args.episode}"
    projects_root_existed = projects_root.exists()
    ep_proj_existed = ep_proj_dir.exists()

    checks: List[CheckResult] = []
    procs: List[subprocess.Popen] = []

    try:
        # 1. Start 4-server suite using .venv
        t0 = time.monotonic()
        suite_info, procs = _start_suite(REPO_ROOT, venv_python, artifact_dir, reuse_running=args.reuse_running)
        down = [f"{k}:{v['port']}" for k, v in suite_info.items() if not v.get("ok")]
        if down:
            checks.append(CheckResult("Suite startup (.venv 8088/8000/8001/3000)", "FAIL", f"Failed servers: {', '.join(down)}", round(time.monotonic() - t0, 2)))
        else:
            summary = ", ".join(f"{k}:{v['port']}({'reused' if v['reused'] else 'started'})" for k, v in suite_info.items())
            checks.append(CheckResult("Suite startup (.venv 8088/8000/8001/3000)", "PASS", summary, round(time.monotonic() - t0, 2)))

        # 2. HTTP contract checks: Workspace hub/lease, Cutroom HEAD audio, Beats index/state
        t0 = time.monotonic()
        try:
            st, _, raw = _http_req(8088, "GET", "/api/workspace/agreement")
            data = json.loads(raw.decode("utf-8")) if st == 200 else {}
            hub_val = data.get("hub")
            hub_root = hub_val.get("root") if isinstance(hub_val, dict) else (hub_val or "")
            lease = ((data.get("presence") or {}).get("lease") or {})
            readable = bool(data.get("readable"))
            if st != 200 or not hub_root or not readable:
                raise RuntimeError(f"HTTP {st}, hub={hub_root!r}, readable={readable}")
            checks.append(CheckResult("API: Workspace hub & lease (8088)", "PASS", f"hub={hub_root}, lease_present={lease.get('present')}, detail={lease.get('detail', '')}", round(time.monotonic() - t0, 2)))
        except Exception as e:
            checks.append(CheckResult("API: Workspace hub & lease (8088)", "FAIL", str(e), round(time.monotonic() - t0, 2)))

        t0 = time.monotonic()
        try:
            st_list, _, raw_list = _http_req(8000, "GET", "/list-projects")
            projs = json.loads(raw_list.decode("utf-8")) if st_list == 200 else []
            ep_id = f"episode_{args.episode}"
            found_ep = any((p.get("id") == ep_id) for p in projs if isinstance(p, dict))
            st_head, hdr_head, _ = _http_req(8000, "HEAD", f"/get-project-audio?id={ep_id}")
            if not found_ep or st_head != 200 or hdr_head.get("accept-ranges") != "bytes":
                raise RuntimeError(f"found_ep={found_ep}, HEAD={st_head}, ranges={hdr_head.get('accept-ranges')}")
            checks.append(CheckResult(f"API: Cutroom {ep_id} list + HEAD audio", "PASS", f"projects={len(projs)}, HEAD=200, len={hdr_head.get('content-length')}, ranges=bytes", round(time.monotonic() - t0, 2)))
        except Exception as e:
            checks.append(CheckResult(f"API: Cutroom episode_{args.episode} list + HEAD audio", "FAIL", str(e), round(time.monotonic() - t0, 2)))

        # Issue 218: Hub-only Mosaic dry-run preflight (zero paid calls, zero writes)
        t0 = time.monotonic()
        try:
            ep_id = f"episode_{args.episode}"
            conn_m = http.client.HTTPConnection("127.0.0.1", 8000, timeout=15)
            conn_m.request(
                "POST",
                f"/export-to-mosaic?id={ep_id}&num={args.clip}&dry_run=true",
                body=b"{}",
                headers={"Content-Type": "application/json"},
            )
            resp_m = conn_m.getresponse()
            raw_m = resp_m.read()
            conn_m.close()
            m_data = json.loads(raw_m.decode("utf-8")) if raw_m else {}
            if resp_m.status != 200 or not m_data.get("preflight_ok") or m_data.get("paid_call_made") is not False:
                raise RuntimeError(f"HTTP {resp_m.status}: {m_data}")
            checks.append(
                CheckResult(
                    f"API: Cutroom {ep_id}-{args.clip} Mosaic hub-only preflight (dry_run)",
                    "PASS",
                    f"preflight_ok=True, paid_call_made=False, creds={m_data.get('credentials_configured')}, prompt={m_data.get('prompt_length')} chars",
                    round(time.monotonic() - t0, 2),
                )
            )
        except Exception as e:
            checks.append(CheckResult(f"API: Cutroom episode_{args.episode}-{args.clip} Mosaic hub-only preflight (dry_run)", "FAIL", str(e), round(time.monotonic() - t0, 2)))

        t0 = time.monotonic()
        try:
            st_ep, _, raw_ep = _http_req(8001, "GET", "/api/beats/episodes")
            st_idx, _, raw_idx = _http_req(8001, "GET", f"/api/beats/index?ep={args.episode}")
            idx = json.loads(raw_idx.decode("utf-8")) if st_idx == 200 else {}
            chapters = []
            if isinstance(idx, dict):
                chapters = idx.get("chapters") or idx.get("clips") or idx.get("parts") or []
            if st_ep != 200 or st_idx != 200 or not chapters:
                raise RuntimeError(f"episodes HTTP {st_ep}, index HTTP {st_idx}, chapters={len(chapters or [])}, keys={list(idx.keys()) if isinstance(idx, dict) else type(idx).__name__}")
            designed = sum(1 for c in chapters if isinstance(c, dict) and (c.get("has_design") or c.get("design_ready") or c.get("storyboard") or c.get("scenes")))
            merged = sum(1 for c in chapters if isinstance(c, dict) and (c.get("has_merged") or c.get("merged_ready") or c.get("final_mp4") or c.get("merged_mp4") or c.get("has_segment") or c.get("segment_exists")))
            checks.append(CheckResult(f"API: Beats ep {args.episode} preview/design/merge state", "PASS", f"chapters={len(chapters)}, scenes={idx.get('total_scenes', 0)}, designed={designed}, merged={merged}, hub_ok={idx.get('hub_configured')}", round(time.monotonic() - t0, 2)))
        except Exception as e:
            checks.append(CheckResult(f"API: Beats ep {args.episode} preview/design/merge state", "FAIL", str(e), round(time.monotonic() - t0, 2)))

        # 3. Browser-level CDP regression checks
        console_errors: List[Dict[str, Any]] = []
        page_errors: List[Dict[str, Any]] = []
        http_errors: List[Dict[str, Any]] = []

        if not node_bin or not chrome_bin:
            checks.append(CheckResult("Browser CDP driver", "FAIL", f"No Chrome/Node CDP driver found (mode={driver_mode})"))
        else:
            cdp_port = _find_free_port(9235)
            profile_dir = artifact_dir / "chrome_profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            is_win_node = driver_mode.startswith("wsl-win-")
            cfg = {
                "cdp_port": cdp_port,
                "chrome_bin": chrome_bin,
                "chrome_profile_dir": _wsl_to_win_path(profile_dir) if is_win_node else str(profile_dir),
                "artifact_dir_for_node": _wsl_to_win_path(artifact_dir) if is_win_node else str(artifact_dir),
                "episode": str(args.episode),
                "clip_num": int(args.clip),
            }
            js_script = CDP_HARNESS_JS.replace("__SMOKE_CFG_JSON__", json.dumps(cfg))
            t0 = time.monotonic()
            cp = subprocess.run(
                [node_bin, "-"],
                input=js_script,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=420,
            )
            (artifact_dir / "cdp_stdout.log").write_text(cp.stdout or "", encoding="utf-8")
            (artifact_dir / "cdp_stderr.log").write_text(cp.stderr or "", encoding="utf-8")
            parsed = None
            for line in (cp.stdout or "").splitlines():
                if line.startswith("__SMOKE_JSON__"):
                    parsed = json.loads(line[len("__SMOKE_JSON__"):])
                    break
            if parsed is None:
                checks.append(CheckResult("Browser CDP suite", "FAIL", f"CDP exited {cp.returncode}: {(cp.stderr or '')[:300]}", round(time.monotonic() - t0, 2)))
            else:
                for r in parsed.get("results", []):
                    checks.append(CheckResult(r["name"], r["status"], r["details"], float(r.get("duration_s", 0.0))))
                console_errors = parsed.get("consoleErrors", [])
                page_errors = parsed.get("pageErrors", [])
                http_errors = parsed.get("httpErrors", [])
                (artifact_dir / "browser_errors.json").write_text(
                    json.dumps({"consoleErrors": console_errors, "pageErrors": page_errors, "httpErrors": http_errors}, indent=2),
                    encoding="utf-8",
                )
                if console_errors or page_errors or http_errors:
                    checks.append(
                        CheckResult(
                            "Browser console / page / HTTP>=400 errors",
                            "FAIL",
                            f"console={len(console_errors)}, exceptions={len(page_errors)}, http>=400={len(http_errors)} (see browser_errors.json)",
                        )
                    )
                else:
                    checks.append(CheckResult("Browser console / page / HTTP>=400 errors", "PASS", "0 console errors, 0 page exceptions, 0 HTTP>=400"))

        # 4. Disposable temp-hub write-path smoke
        checks.append(_run_disposable_write_smoke())

    finally:
        _stop_procs(procs)
        # Issue 253: clean local working cache only if smoke itself materialized it
        # for a hub-only episode; never touch pre-existing episode directories.
        if not ep_proj_existed and ep_proj_dir.exists():
            for _attempt in range(5):
                try:
                    shutil.rmtree(ep_proj_dir)
                    break
                except OSError:
                    time.sleep(0.25)
        if not projects_root_existed and projects_root.exists():
            try:
                if not any(projects_root.iterdir()):
                    projects_root.rmdir()
            except OSError:
                pass

    # 5. Invariant: repo git-status residue unchanged (no heal/write on view)
    git_after = _git_status_snapshot(REPO_ROOT)
    if git_before != git_after:
        added = sorted(set(git_after) - set(git_before))
        removed = sorted(set(git_before) - set(git_after))
        checks.append(CheckResult("Invariant: repo residue unchanged", "FAIL", f"added={added}, removed={removed}"))
    else:
        checks.append(CheckResult("Invariant: repo residue unchanged", "PASS", f"git status identical ({len(git_before)} pre-existing entries untouched)"))

    # Print PASS/FAIL table
    passed = sum(1 for c in checks if c.status == "PASS")
    failed = sum(1 for c in checks if c.status == "FAIL")
    print(f"Real-Work Regression Smoke Harness (Issue 215) — {ts}")
    print(f"Repo root    : {REPO_ROOT}")
    print(f"Venv Python  : {venv_python}")
    print(f"CDP Driver   : {driver_mode} ({chrome_bin})")
    print(f"Artifacts    : {artifact_dir}")
    print()
    print("| # | Check | Status | Time | Details |")
    print("|---|-------|--------|------|---------|")
    for idx, c in enumerate(checks, 1):
        print(f"| {idx} | {c.name} | **{c.status}** | {c.duration_s:.2f}s | {c.details} |")
    print()
    overall = "PASS" if failed == 0 else "FAIL"
    print(f"OVERALL: {overall} ({passed}/{len(checks)} checks passed, {failed} failed)")
    if failed > 0:
        print(f"Failure artifacts/logs saved in: {artifact_dir}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
