"""Shared venv-aware Python interpreter resolver (Issues 186 + 187).

On WSL (and dual-env machines), Cockpit/Cutroom/Beats may be launched with bare
system ``python3`` (e.g. ``/usr/bin/python3``) that lacks ``typer`` or ``manim``
while a repo/workspace ``.venv`` has the full Cutroom + Manim stack.

Call ``resolve_python(("manim",))`` or ``resolve_python(("typer",))`` (or both)
before spawning subprocesses instead of passing bare ``sys.executable``.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

_CACHE = {}


def _can_import_current(modules):
    for mod in modules:
        try:
            if importlib.util.find_spec(mod) is None:
                return False
        except Exception:
            return False
    return True


def _probe_python(exe, modules, timeout=8):
    code = "import " + ", ".join(modules)
    try:
        res = subprocess.run(
            [str(exe), "-c", code],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return res.returncode == 0
    except Exception:
        return False


def _candidate_pythons(anchor=None, include_manim_which=False):
    seen = set()
    cands = []

    def _add(p):
        if not p:
            return
        try:
            s = str(p)
        except Exception:
            return
        if s in seen:
            return
        if os.path.isfile(s) and os.access(s, os.X_OK):
            seen.add(s)
            cands.append(s)

    for env_key in ("DDMA_PYTHON", "MANIM_PYTHON"):
        _add(os.environ.get(env_key))

    here = Path(anchor).resolve() if anchor else Path(__file__).resolve()
    ddma_dir = here.parent if here.is_file() else here
    if ddma_dir.name == "scratch":
        ddma_dir = ddma_dir.parent
    repo_root = ddma_dir.parent
    parent_root = repo_root.parent

    rel_bins = ("bin/python", "bin/python3", "Scripts/python.exe")
    for base in (ddma_dir, repo_root, parent_root):
        for vname in (".venv", "venv"):
            for rb in rel_bins:
                _add(base / vname / rb)

    if include_manim_which:
        manim_bin = shutil.which("manim")
        if manim_bin:
            mdir = Path(manim_bin).resolve().parent
            for name in ("python", "python3", "python.exe"):
                _add(mdir / name)

    return cands


def resolve_python(required_modules=("manim",), anchor=None, fallback=None):
    """Return a Python executable that can import all ``required_modules``.

    1. Returns ``sys.executable`` immediately if the current interpreter already
       has all ``required_modules``.
    2. Otherwise probes ``DDMA_PYTHON``/``MANIM_PYTHON``, ``<ddma>/.venv``,
       ``<repo>/.venv``, ``<repo>/../.venv``, and (when ``manim`` is required)
       the sibling python next to ``shutil.which("manim")``.
    3. Caches the result per ``required_modules`` tuple. Falls back to
       ``fallback`` (default ``sys.executable``) if no capable interpreter is
       found.
    """
    mods = tuple(str(m).strip() for m in required_modules if str(m).strip())
    if not mods:
        return sys.executable
    if mods in _CACHE:
        return _CACHE[mods]

    if _can_import_current(mods):
        _CACHE[mods] = sys.executable
        return sys.executable

    for cand in _candidate_pythons(anchor=anchor, include_manim_which=("manim" in mods)):
        if _probe_python(cand, mods):
            _CACHE[mods] = cand
            return cand

    return fallback if fallback is not None else sys.executable


def clear_cache():
    """Clear the interpreter resolution cache (for tests)."""
    _CACHE.clear()
