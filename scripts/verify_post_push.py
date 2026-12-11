#!/usr/bin/env python3
"""One-command post-push verification for deepDive + mdIngest (Issue 181).

Read-only verification against remotes and local clones:
  1. Remote heads of both repos (deepDive, mdIngest) at expected commits.
  2. Changed shared files byte-identical across both repos (reuses scripts/check_fanout.py).
  3. Spec + appended build summary + mocks present in deepDive only.
  4. No plan/data/media leakage into mdIngest (code-only tree).
  5. Relevant tests pass; pre-existing failures named explicitly, not hidden.
  6. Output: one PASS/FAIL table, non-zero exit on any FAIL.

Guardrails:
  - Strictly read-only against remotes, local clones, and dd_hub.
  - Never stashes, resets, or deletes dirty-tree residue; reports it explicitly.
  - Explicitly reports which side (WSL vs Windows) was verified.
  - Does not write to the Bug Tracker or dd_hub.
"""
import argparse
import hashlib
import os
import platform
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


# Legacy pre-Dec-1 template demo clips already tracked in mdIngest/src/vid/.
# Noted explicitly in Check 4 output (never hidden); any other media in mdIngest
# fails Check 4 immediately.
LEGACY_MDINGEST_SRC_VID = frozenset({
    "src/vid/220-qualia.mp4",
    "src/vid/223-Life-after-Death.mp4",
    "src/vid/223-axioms.mp4",
    "src/vid/223-consensus-GR-QM.mp4",
    "src/vid/223-standard-model.mp4",
    "src/vid/231-f(x)=y.mp4",
    "src/vid/233-intro.mp4",
    "src/vid/233-suffering.mp4",
    "src/vid/234-intro.mp4",
    "src/vid/236-intro.mp4",
    "src/vid/236-physical-AI.mp4",
    "src/vid/237-pizza-day.mp4",
    "src/vid/238-GR-vs-QM.mp4",
    "src/vid/238-information-bottle-neck.mp4",
    "src/vid/238-string-theory-vs-Sankhya.mp4",
})

MEDIA_EXTENSIONS = frozenset({
    ".mp4", ".mp3", ".wav", ".m4a", ".mov", ".mkv", ".webm", ".aac", ".flac", ".ogg",
})

FORBIDDEN_MDINGEST_PREFIXES = (
    "defect-specs/",
    "ddma/personal_beats/",
    "ddma/projects/",
    "ddma/clips/",
    "ddma/manims/",
    "ddma/mosaics/",
    "ddma/backups/",
    "ingest/backups/",
    "src/ddma/docs/episodes/",
)

# Shared-code paths that must be mirrored from deepDive -> mdIngest when changed.
DEEPDIVE_ONLY_SUBPATHS = (
    "ddma/personal_beats/",
    "ddma/projects/",
    "ddma/clips/",
    "ddma/manims/",
    "ddma/mosaics/",
    "ddma/backups/",
    "ddma/docs/episodes/",
    "ddma/docs/episodes.json",
    "ddma/docs/plan.json",
    "ddma/plan.json",
    "ddma/settings.json",
    "ddma/generated_archetypes.json",
    "ingest/settings.json",
    "ingest/backups/",
)

# Known pre-existing WSL test failures (named explicitly, never hidden).
# Maps relative test file -> {test_method_name: brief_reason}.
KNOWN_PREEXISTING_FAILURES: Dict[str, Dict[str, str]] = {
    "ddma/tests/test_hub_selection_precedence.py": {
        "test_hub_selection_precedence": "WSL system python3 missing optional dep 'typer'",
    },
    "ddma/tests/test_manim_fresh_design_directive.py": {
        "test_v8_links_kind_design_fallback_and_qr_decode": "WSL missing QR/render optional dep",
    },
    "ddma/tests/test_manim_fresh_tex.py": {
        "test_v1_pmatrix_renders_to_real_svg_rows_and_manim_mp4": "WSL missing TeX/Manim render stack",
        "test_v3_unrenderable_construct_fails_cleanly_naming_construct": "WSL missing TeX/Manim render stack",
        "test_rows_render_svg": "WSL missing TeX/Manim render stack",
        "test_wide_equation_splits": "WSL missing TeX/Manim render stack",
    },
    "ddma/tests/test_mosaic_pipeline_recovery.py": {
        "test_safe_load_json_resilience_to_missing_and_corrupt_files": "pre-existing assertion drift",
        "test_self_healing_recovers_stuck_95_percent_job": "pre-existing assertion drift",
    },
    "ddma/tests/test_spec_h2_composite_assembler.py": {
        "test_panel_lands_completed_250_1_design_in_node_harness": "WSL node harness fixture/env",
        "test_v1_v2_v3_single_footer_all_kinds_and_design_artifacts_preserves_stored_design": "WSL render/node fixture",
        "test_v1_v9_configurator_dom_prefill_reset_and_clip_switch": "WSL node harness fixture/env",
        "test_v5_v8_squishiness_progress_and_prompt_integrity": "WSL node harness fixture/env",
        "test_v6_spec_h2_xxix_no_longform_captions_and_recentered_boxes_below_host_strip": "WSL render fixture",
    },
}


@dataclass
class CheckResult:
    index: int
    name: str
    passed: bool
    summary: str
    details: List[str] = field(default_factory=list)


def detect_side() -> Tuple[str, str]:
    """Return (side_label, untouched_note) describing where verification ran."""
    sys_name = platform.system()
    if sys_name == "Linux":
        try:
            ver = Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            ver = ""
        if "microsoft" in ver or "wsl" in ver:
            return (
                f"WSL ({platform.node()}, Linux {platform.release()})",
                "Windows clones untouched; verified WSL clones + read-only remote ls-remote.",
            )
        return (
            f"Linux ({platform.node()}, {platform.release()})",
            "Windows clones untouched; verified Linux clones + read-only remote ls-remote.",
        )
    if sys_name == "Windows":
        return (
            f"Windows ({platform.node()})",
            "WSL clones untouched; verified Windows clones + read-only remote ls-remote.",
        )
    return (
        f"{sys_name} ({platform.node()})",
        "Other clones untouched; verified local clones + read-only remote ls-remote.",
    )


def default_repo_paths() -> Tuple[Path, Path]:
    """Locate sibling deepDive and mdIngest repos whether run from either clone."""
    repo_root = Path(__file__).resolve().parent.parent
    parent = repo_root.parent
    deepdive = parent / "deepDive"
    mdingest = parent / "mdIngest"
    if repo_root.name == "deepDive":
        deepdive = repo_root
    elif repo_root.name == "mdIngest":
        mdingest = repo_root
    return deepdive, mdingest


def _run_git(repo: Path, args: Sequence[str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def collect_repo_residue(repo: Path) -> Tuple[List[str], List[str]]:
    """Read-only collection of dirty-tree lines and stash entries."""
    st = _run_git(repo, ["status", "--porcelain"])
    dirty = [line for line in st.stdout.splitlines() if line.strip()] if st.returncode == 0 else [
        f"<git status error: {st.stderr.strip()}>"
    ]
    sl = _run_git(repo, ["stash", "list"])
    stashes = [line for line in sl.stdout.splitlines() if line.strip()] if sl.returncode == 0 else []
    return dirty, stashes


def _sha_matches(actual: str, expected: str) -> bool:
    if not actual or not expected:
        return False
    a = actual.strip().lower()
    e = expected.strip().lower()
    return a == e or a.startswith(e) or e.startswith(a)


def _blob_sha(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def check_remote_heads(
    deepdive: Path,
    mdingest: Path,
    remote: str = "origin",
    expected_deepdive: Optional[str] = None,
    expected_mdingest: Optional[str] = None,
) -> CheckResult:
    """Check 1: Remote heads of both repos match expected commits (read-only ls-remote)."""
    details: List[str] = []
    summaries: List[str] = []
    ok = True

    for label, repo, expected in (
        ("deepDive", deepdive, expected_deepdive),
        ("mdIngest", mdingest, expected_mdingest),
    ):
        if not (repo / ".git").exists():
            ok = False
            summaries.append(f"{label}=MISSING")
            details.append(f"{label}: not a git repo at {repo}")
            continue

        head_res = _run_git(repo, ["rev-parse", "HEAD"])
        branch_res = _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
        if head_res.returncode != 0:
            ok = False
            summaries.append(f"{label}=ERR")
            details.append(f"{label}: git rev-parse HEAD failed: {head_res.stderr.strip()}")
            continue

        local_sha = head_res.stdout.strip()
        branch = branch_res.stdout.strip() if branch_res.returncode == 0 else "HEAD"
        ref_query = f"refs/heads/{branch}" if branch and branch != "HEAD" else "HEAD"

        ls_res = _run_git(repo, ["ls-remote", remote, ref_query], timeout=30)
        if ls_res.returncode != 0 or not ls_res.stdout.strip():
            ok = False
            summaries.append(f"{label}=REMOTE_ERR")
            err = ls_res.stderr.strip() or f"no ref {ref_query} on remote {remote}"
            details.append(f"{label}: git ls-remote {remote} {ref_query} failed: {err}")
            continue

        remote_sha = ls_res.stdout.strip().splitlines()[0].split()[0]
        target = expected if expected else local_sha
        remote_ok = _sha_matches(remote_sha, target)
        local_ok = _sha_matches(local_sha, target)

        if remote_ok and local_ok:
            summaries.append(f"{label}={remote_sha[:8]}")
            details.append(
                f"{label} ({branch}): local={local_sha[:8]} remote({remote})={remote_sha[:8]} "
                f"expected={target[:8]} [OK]"
            )
        else:
            ok = False
            summaries.append(f"{label}={remote_sha[:8]}!={target[:8]}")
            details.append(
                f"{label} ({branch}): MISMATCH local={local_sha[:8]} remote({remote})={remote_sha[:8]} "
                f"expected={target[:8]}"
            )

    return CheckResult(
        index=1,
        name="Remote heads",
        passed=ok,
        summary=", ".join(summaries),
        details=details,
    )


def _is_shared_code_path(rel_posix: str) -> bool:
    if rel_posix in ("settings.template.json", "scripts/verify_post_push.py"):
        return True
    if not (rel_posix.startswith("ingest/") or rel_posix.startswith("ddma/")):
        return False
    for prefix in DEEPDIVE_ONLY_SUBPATHS:
        if rel_posix == prefix or rel_posix.startswith(prefix):
            return False
    if rel_posix.endswith(".pyc") or "/__pycache__/" in rel_posix:
        return False
    return True


def check_fanout_parity(deepdive: Path, mdingest: Path) -> CheckResult:
    """Check 2: Changed shared files byte-identical across both repos via check_fanout.py."""
    fanout_script = deepdive / "scripts" / "check_fanout.py"
    if not fanout_script.exists():
        return CheckResult(
            index=2,
            name="Fan-out parity",
            passed=False,
            summary="scripts/check_fanout.py missing",
            details=[f"Missing {fanout_script}"],
        )

    env = os.environ.copy()
    env["DEEPDIVE_DIR"] = str(deepdive)
    env["MDINGEST_DIR"] = str(mdingest)
    res = subprocess.run(
        [sys.executable, str(fanout_script)],
        cwd=str(deepdive),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    lines = [l for l in (res.stdout + "\n" + res.stderr).splitlines() if l.strip()]
    fail_lines = [l for l in lines if l.startswith("FAIL") or "out of sync" in l]
    ok_count = sum(1 for l in lines if l.startswith("ok:"))

    # Also verify any shared-scope files touched in deepDive HEAD exist and byte-match in mdIngest.
    diff_res = _run_git(deepdive, ["diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"])
    extra_mismatches: List[str] = []
    if diff_res.returncode == 0:
        for rel in [x.strip() for x in diff_res.stdout.splitlines() if x.strip()]:
            if not _is_shared_code_path(rel):
                continue
            src = deepdive / rel
            dst = mdingest / rel
            if src.exists() and not dst.exists():
                extra_mismatches.append(f"HEAD shared file missing in mdIngest: {rel}")
            elif src.exists() and dst.exists() and _blob_sha(src) != _blob_sha(dst):
                extra_mismatches.append(f"HEAD shared file byte mismatch in mdIngest: {rel}")

    passed = (res.returncode == 0) and not extra_mismatches
    if passed:
        summary = f"check_fanout.py OK ({ok_count} pairs byte-identical)"
        details = [f"scripts/check_fanout.py exited 0 ({ok_count} pairs verified)."]
    else:
        summary = f"FAIL ({len(fail_lines) + len(extra_mismatches)} mismatch/error)"
        details = fail_lines + extra_mismatches
        if not details:
            details = lines[-10:] if lines else [f"check_fanout.py exited {res.returncode}"]

    return CheckResult(
        index=2,
        name="Fan-out parity",
        passed=passed,
        summary=summary,
        details=details,
    )


def _pick_target_spec(deepdive: Path, spec_arg: Optional[str]) -> Tuple[Optional[Path], str]:
    specs_dir = deepdive / "defect-specs"
    if spec_arg:
        p = Path(spec_arg)
        if not p.is_absolute():
            cand = specs_dir / spec_arg
            p = cand if cand.exists() else (deepdive / spec_arg)
        return (p if p.exists() else None), f"explicit (--spec {spec_arg})"

    # Prefer spec touched by deepDive HEAD commit
    diff_res = _run_git(deepdive, ["diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"])
    if diff_res.returncode == 0:
        head_specs = [
            deepdive / rel.strip()
            for rel in diff_res.stdout.splitlines()
            if rel.strip().startswith("defect-specs/") and rel.strip().endswith(".md")
        ]
        head_specs = [p for p in head_specs if p.exists()]
        if head_specs:
            return sorted(head_specs)[-1], "from deepDive HEAD commit"

    # Otherwise fall back to most recently modified spec in deepDive/defect-specs/
    if specs_dir.is_dir():
        mds = [p for p in specs_dir.glob("*.md") if p.is_file()]
        if mds:
            latest = max(mds, key=lambda p: p.stat().st_mtime)
            return latest, "latest on disk in deepDive/defect-specs/"
    return None, "none found"


def check_spec_and_summary(
    deepdive: Path,
    mdingest: Path,
    spec_arg: Optional[str] = None,
) -> CheckResult:
    """Check 3: Spec + appended build summary + mocks present in deepDive only."""
    details: List[str] = []
    ok = True

    # 3a. Ensure mdIngest has NO defect-specs or mocks
    md_specs_dir = mdingest / "defect-specs"
    if md_specs_dir.exists():
        ok = False
        details.append(f"LEAK: defect-specs/ directory exists in mdIngest ({md_specs_dir})")

    md_tracked = _run_git(mdingest, ["ls-files", "defect-specs"])
    if md_tracked.returncode == 0 and md_tracked.stdout.strip():
        ok = False
        for line in md_tracked.stdout.splitlines():
            details.append(f"LEAK: tracked spec/mock in mdIngest: {line}")

    # 3b. Locate target spec in deepDive
    spec_path, source_note = _pick_target_spec(deepdive, spec_arg)
    if spec_path is None or not spec_path.exists():
        ok = False
        details.append(f"Missing spec in deepDive/defect-specs/ ({source_note})")
        return CheckResult(
            index=3,
            name="Spec + summary + mocks",
            passed=False,
            summary="spec missing in deepDive",
            details=details,
        )

    text = spec_path.read_text(encoding="utf-8", errors="replace")
    summary_match = re.search(r"^#{2,3}\s+Build\s+Summary\b.*$", text, flags=re.IGNORECASE | re.MULTILINE)
    if not summary_match:
        ok = False
        details.append(f"Spec {spec_path.name} is missing an appended '## Build Summary' section.")
    else:
        trailing = text[summary_match.end():].strip()
        if len(trailing) < 20:
            ok = False
            details.append(f"Spec {spec_path.name} has an empty '## Build Summary' section.")
        else:
            details.append(f"Spec: {spec_path.name} ({source_note}) — Build Summary present.")

    # 3c. Verify any mocks referenced in the spec (defect-specs/mocks/<file.ext>) exist in deepDive only
    mock_refs = sorted(set(re.findall(r"defect-specs/mocks/([A-Za-z0-9_-]+\.[A-Za-z0-9]+)", text)))
    for mock_name in mock_refs:
        dd_mock = deepdive / "defect-specs" / "mocks" / mock_name
        md_mock = mdingest / "defect-specs" / "mocks" / mock_name
        if not dd_mock.exists():
            ok = False
            details.append(f"Referenced mock missing in deepDive: defect-specs/mocks/{mock_name}")
        if md_mock.exists():
            ok = False
            details.append(f"LEAK: mock exists in mdIngest: defect-specs/mocks/{mock_name}")
    if mock_refs and ok:
        details.append(f"Mocks verified in deepDive only ({len(mock_refs)} referenced).")
    elif not mock_refs:
        details.append("No mock files referenced (CLI-only / none required); mdIngest defect-specs absent.")

    summary = f"{spec_path.name} OK (deepDive only)" if ok else f"FAIL ({spec_path.name})"
    return CheckResult(
        index=3,
        name="Spec + summary + mocks",
        passed=ok,
        summary=summary,
        details=details,
    )


def check_mdingest_no_leakage(mdingest: Path) -> CheckResult:
    """Check 4: No plan/data/media leakage into mdIngest (code-only tree)."""
    tracked_res = _run_git(mdingest, ["ls-files"])
    untracked_res = _run_git(mdingest, ["ls-files", "--others", "--exclude-standard"])
    if tracked_res.returncode != 0:
        return CheckResult(
            index=4,
            name="No mdIngest leakage",
            passed=False,
            summary="git ls-files failed",
            details=[tracked_res.stderr.strip()],
        )

    files = sorted(set(
        [f.strip() for f in tracked_res.stdout.splitlines() if f.strip()]
        + [f.strip() for f in untracked_res.stdout.splitlines() if f.strip()]
    ))

    leaks: List[str] = []
    legacy_vid_present: List[str] = []

    for rel in files:
        norm = rel.replace("\\", "/")
        name = Path(norm).name
        ext = Path(norm).suffix.lower()

        if name == "settings.json":
            leaks.append(f"live secret file: {norm}")
            continue
        if name == "plan.json":
            leaks.append(f"plan data file: {norm}")
            continue
        if re.fullmatch(r"src/\d+\.md", norm):
            leaks.append(f"episode markdown: {norm}")
            continue

        prefix_hit = False
        for pref in FORBIDDEN_MDINGEST_PREFIXES:
            if norm.startswith(pref):
                # Allow template placeholder episodes.json and .gitkeep in src/ddma/docs/episodes/
                if norm == "src/ddma/docs/episodes/.gitkeep":
                    continue
                leaks.append(f"deepDive-only path ({pref}): {norm}")
                prefix_hit = True
                break
        if prefix_hit:
            continue

        if ext in MEDIA_EXTENSIONS:
            if norm in LEGACY_MDINGEST_SRC_VID:
                legacy_vid_present.append(norm)
            else:
                leaks.append(f"binary media file: {norm}")

    passed = len(leaks) == 0
    if passed:
        note = (
            f"0 leaks ({len(legacy_vid_present)} pre-Dec-1 legacy src/vid/ template clips noted)"
            if legacy_vid_present
            else "0 leaks (code-only tree clean)"
        )
        details = [f"Scanned {len(files)} tracked+untracked files in mdIngest: 0 leaks."]
        if legacy_vid_present:
            details.append(
                f"Pre-Dec-1 legacy template clips in mdIngest/src/vid/ (unchanged): {len(legacy_vid_present)} files."
            )
    else:
        note = f"FAIL ({len(leaks)} leaked file(s))"
        details = [f"LEAK: {item}" for item in leaks]

    return CheckResult(
        index=4,
        name="No mdIngest leakage",
        passed=passed,
        summary=note,
        details=details,
    )


def _discover_test_files(deepdive: Path, explicit_tests: Optional[Sequence[str]]) -> List[Path]:
    if explicit_tests:
        out: List[Path] = []
        for item in explicit_tests:
            p = Path(item)
            if not p.is_absolute():
                p = deepdive / item
            out.append(p)
        return out

    files: List[Path] = []
    for sub in ("ingest/tests", "ddma/tests"):
        d = deepdive / sub
        if d.is_dir():
            files.extend(sorted(d.glob("test_*.py")))
    return files


def _parse_unittest_failures(output: str) -> Tuple[int, List[str]]:
    """Return (ran_count, list_of_failed_method_names) from unittest stderr/stdout."""
    ran = 0
    m = re.search(r"Ran (\d+) tests? in", output)
    if m:
        ran = int(m.group(1))
    failed: List[str] = []
    for line in output.splitlines():
        fm = re.match(r"^(?:FAIL|ERROR):\s+([^\s(]+)", line)
        if fm:
            failed.append(fm.group(1))
    return ran, failed


def _resolve_test_python(deepdive: Path) -> str:
    """Resolve a capable venv Python for Check 5 instead of bare /usr/bin/python3."""
    ddma_dir = deepdive / "ddma"
    anchor = ddma_dir / "venv_python.py"
    if anchor.is_file():
        ddma_str = str(ddma_dir)
        added = ddma_str not in sys.path
        if added:
            sys.path.insert(0, ddma_str)
        try:
            import venv_python  # type: ignore
            for mods in (("manim", "typer"), ("typer",)):
                py = venv_python.resolve_python(mods, anchor=str(anchor), fallback="")
                if py:
                    return py
        except Exception:
            pass
        finally:
            if added and ddma_str in sys.path:
                sys.path.remove(ddma_str)
    for rel in (".venv/bin/python", ".venv/Scripts/python.exe", "ddma/.venv/bin/python"):
        cand = deepdive / rel
        if cand.is_file() and os.access(str(cand), os.X_OK):
            return str(cand)
    return sys.executable


def check_relevant_tests(
    deepdive: Path,
    explicit_tests: Optional[Sequence[str]] = None,
    timeout_per_file: int = 90,
) -> Tuple[CheckResult, List[str]]:
    """Check 5: Run relevant unittest suites; name pre-existing failures explicitly."""
    test_files = _discover_test_files(deepdive, explicit_tests)
    if not test_files:
        return (
            CheckResult(
                index=5,
                name="Relevant tests",
                passed=False,
                summary="no test files found",
                details=["No unittest files discovered."],
            ),
            [],
        )

    test_py = _resolve_test_python(deepdive)
    total_ran = 0
    passed_files = 0
    unexpected_failures: List[str] = []
    preexisting_named: List[str] = []
    details: List[str] = [f"Test Python: {test_py}"]

    for tf in test_files:
        try:
            rel = tf.relative_to(deepdive).as_posix()
        except ValueError:
            rel = tf.as_posix()

        if not tf.exists():
            unexpected_failures.append(f"{rel}: file not found")
            continue

        # Run each test file in its own subdir context so ddma/tests and ingest/tests
        # never collide on module names like test_hub_selection_precedence.
        pkg_root = tf.parent.parent  # ddma/ or ingest/
        env = os.environ.copy()
        env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{deepdive}"

        try:
            res = subprocess.run(
                [test_py, "-m", "unittest", tf.stem],
                cwd=str(tf.parent),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_per_file,
            )
        except subprocess.TimeoutExpired:
            unexpected_failures.append(f"{rel}: timed out after {timeout_per_file}s")
            continue

        combined = res.stderr + "\n" + res.stdout
        ran, failed_methods = _parse_unittest_failures(combined)
        if res.returncode == 5 and ran == 0 and not failed_methods:
            # Python 3.12+ unittest exits 5 when a file uses pytest-style def test_*()
            # functions instead of unittest.TestCase (e.g. test_issue_204_toc_keyword_map.py).
            try:
                pres = subprocess.run(
                    [test_py, "-m", "pytest", "-q", str(tf)],
                    cwd=str(tf.parent),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_per_file,
                )
            except subprocess.TimeoutExpired:
                unexpected_failures.append(f"{rel}: pytest timed out after {timeout_per_file}s")
                continue
            pout = pres.stdout + "\n" + pres.stderr
            pm = re.search(r"(\d+)\s+passed", pout)
            fm_cnt = re.search(r"(\d+)\s+failed", pout)
            total_ran += (int(pm.group(1)) if pm else 0) + (int(fm_cnt.group(1)) if fm_cnt else 0)
            if pres.returncode == 0:
                passed_files += 1
                continue
            pfailed = re.findall(r"^FAILED\s+[^\s:]+::([^\s]+)", pout, flags=re.M)
            if not pfailed:
                unexpected_failures.append(f"{rel}: pytest exited {pres.returncode}")
            else:
                known_map = KNOWN_PREEXISTING_FAILURES.get(rel, {})
                for method in pfailed:
                    if method in known_map:
                        preexisting_named.append(f"{rel}::{method} ({known_map[method]})")
                    else:
                        unexpected_failures.append(f"{rel}::{method}")
            continue

        total_ran += ran

        if res.returncode == 0:
            passed_files += 1
            continue

        known_map = KNOWN_PREEXISTING_FAILURES.get(rel, {})
        if not failed_methods:
            unexpected_failures.append(f"{rel}: exited {res.returncode} (unparsed failure)")
            continue

        for method in failed_methods:
            if method in known_map:
                preexisting_named.append(f"{rel}::{method} ({known_map[method]})")
            else:
                unexpected_failures.append(f"{rel}::{method}")

    ok = len(unexpected_failures) == 0
    if ok:
        if preexisting_named:
            summary = (
                f"{passed_files}/{len(test_files)} suites green ({total_ran} tests); "
                f"{len(preexisting_named)} pre-existing named"
            )
        else:
            summary = f"{passed_files}/{len(test_files)} suites green ({total_ran} tests, 0 failures)"
    else:
        summary = f"FAIL ({len(unexpected_failures)} unexpected failure(s))"

    details.append(f"Executed {len(test_files)} unittest files ({total_ran} total tests).")
    for item in unexpected_failures:
        details.append(f"UNEXPECTED FAIL: {item}")

    return (
        CheckResult(
            index=5,
            name="Relevant tests",
            passed=ok,
            summary=summary,
            details=details,
        ),
        preexisting_named,
    )


def format_report(
    side_label: str,
    untouched_note: str,
    deepdive: Path,
    mdingest: Path,
    results: Sequence[CheckResult],
    dd_residue: Tuple[List[str], List[str]],
    md_residue: Tuple[List[str], List[str]],
    preexisting_named: Sequence[str],
) -> str:
    """Format one clean PASS/FAIL table + explicit residue and pre-existing failure notes."""
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines: List[str] = [
        f"Post-Push Verification (Issue 181) — {now_str}",
        f"Side verified : {side_label}",
        f"Scope note    : {untouched_note}",
        f"deepDive path : {deepdive}",
        f"mdIngest path : {mdingest}",
        f"Test Python   : {_resolve_test_python(deepdive)}",
        "",
    ]

    headers = ("#", "Check", "Status", "Details")
    rows = [
        (str(r.index), r.name, "PASS" if r.passed else "FAIL", r.summary)
        for r in results
    ]
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows))
        for i in range(4)
    ]

    def fmt_row(cols: Tuple[str, str, str, str]) -> str:
        return "| " + " | ".join(cols[i].ljust(widths[i]) for i in range(4)) + " |"

    sep = "|-" + "-|-".join("-" * w for w in widths) + "-|"
    lines.append(fmt_row(headers))
    lines.append(sep)
    for row in rows:
        lines.append(fmt_row(row))

    # Dirty-tree residue (explicitly reported, never hidden or modified)
    lines.append("")
    lines.append("Dirty-tree residue (reported explicitly, untouched):")
    for label, (dirty, stashes) in (("deepDive", dd_residue), ("mdIngest", md_residue)):
        if not dirty and not stashes:
            lines.append(f"  - {label}: clean (0 modified/untracked, 0 stashes)")
        else:
            lines.append(f"  - {label}: {len(dirty)} dirty entry(ies), {len(stashes)} stash(es)")
            for d in dirty:
                lines.append(f"      {d}")
            for s in stashes:
                lines.append(f"      stash: {s}")

    # Pre-existing test failures (named explicitly, never hidden)
    if preexisting_named:
        lines.append("")
        lines.append(f"Pre-existing test failures ({len(preexisting_named)}, named explicitly — not hidden):")
        for item in preexisting_named:
            lines.append(f"  - {item}")

    # Failure details for any FAIL check
    failed_checks = [r for r in results if not r.passed]
    if failed_checks:
        lines.append("")
        lines.append("Failure details:")
        for r in failed_checks:
            lines.append(f"  [Check {r.index}: {r.name}]")
            for d in r.details:
                lines.append(f"    - {d}")

    lines.append("")
    passed_count = sum(1 for r in results if r.passed)
    if not failed_checks:
        lines.append(f"OVERALL: PASS ({passed_count}/{len(results)} checks passed)")
    else:
        lines.append(f"OVERALL: FAIL ({len(failed_checks)}/{len(results)} checks failed)")

    return "\n".join(lines)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    default_dd, default_md = default_repo_paths()
    parser = argparse.ArgumentParser(
        description="One-command read-only post-push verification for deepDive + mdIngest."
    )
    parser.add_argument("--deepdive", type=Path, default=default_dd, help="Path to deepDive clone")
    parser.add_argument("--mdingest", type=Path, default=default_md, help="Path to mdIngest clone")
    parser.add_argument("--remote", default="origin", help="Git remote name (default: origin)")
    parser.add_argument("--deepdive-head", default=None, help="Expected deepDive commit SHA (or prefix)")
    parser.add_argument("--mdingest-head", default=None, help="Expected mdIngest commit SHA (or prefix)")
    parser.add_argument("--spec", default=None, help="Specific spec filename in deepDive/defect-specs/")
    parser.add_argument(
        "--tests",
        nargs="+",
        default=None,
        help="Specific unittest files (relative to deepDive or absolute) to run for Check 5",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    deepdive = args.deepdive.resolve()
    mdingest = args.mdingest.resolve()

    side_label, untouched_note = detect_side()
    dd_residue = collect_repo_residue(deepdive)
    md_residue = collect_repo_residue(mdingest)

    r1 = check_remote_heads(
        deepdive,
        mdingest,
        remote=args.remote,
        expected_deepdive=args.deepdive_head,
        expected_mdingest=args.mdingest_head,
    )
    r2 = check_fanout_parity(deepdive, mdingest)
    r3 = check_spec_and_summary(deepdive, mdingest, spec_arg=args.spec)
    r4 = check_mdingest_no_leakage(mdingest)
    r5, preexisting_named = check_relevant_tests(deepdive, explicit_tests=args.tests)

    results = [r1, r2, r3, r4, r5]
    report = format_report(
        side_label=side_label,
        untouched_note=untouched_note,
        deepdive=deepdive,
        mdingest=mdingest,
        results=results,
        dd_residue=dd_residue,
        md_residue=md_residue,
        preexisting_named=preexisting_named,
    )
    print(report)
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
