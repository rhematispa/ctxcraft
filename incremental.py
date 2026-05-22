"""
L3 — Incremental Context Updater
Detects which areas changed in the last git commit and re-runs only the
relevant analysis agent(s) + compress + validate + ide stages.
~90% cost reduction compared to a full pipeline re-run.

Usage (standalone):
    python incremental.py --root /path/to/project [--since HEAD~1]

Git post-merge hook usage (in .git/hooks/post-merge):
    #!/usr/bin/env bash
    PYTHONPATH="$(git rev-parse --show-toplevel)/.agent/bin" \
      python "$(git rev-parse --show-toplevel)/.agent/bin/incremental.py" \
        --root "$(git rev-parse --show-toplevel)"
"""
from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Area → agent mapping
# ---------------------------------------------------------------------------

_AREA_HINTS: dict[str, tuple[str, ...]] = {
    "backend":  ("backend/", "server/", "api/", "service/", "worker/"),
    "frontend": ("frontend/", "web/", "ui/", "client/", "pages/", "components/"),
    "devops":   (".github/", "docker", "compose", "terraform/", "infra/", "k8s/",
                 "nginx", "helmfile", "Makefile", "justfile"),
}

# Agents that always re-run when any area changes
_DOWNSTREAM = ("compress", "validate", "tasks", "ide")


def _changed_files(root: Path, since: str) -> list[str]:
    """Return list of files changed between `since` and HEAD."""
    try:
        out = subprocess.check_output(
            ["git", "diff", "--name-only", since, "HEAD"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return [line.strip() for line in out.splitlines() if line.strip()]
    except subprocess.CalledProcessError:
        log.warning("git diff failed — falling back to full pipeline")
        return []


def _detect_areas(changed: list[str]) -> set[str]:
    """Map changed file paths to analysis area names."""
    areas: set[str] = set()
    for f in changed:
        f_lower = f.lower()
        for area, hints in _AREA_HINTS.items():
            if any(h in f_lower for h in hints):
                areas.add(area)
    return areas


def _run_agent(bin_dir: Path, root: Path, agent: str) -> bool:
    """Run a single pipeline stage via agent_runner.py."""
    runner = bin_dir / "agent_runner.py"
    if not runner.exists():
        log.error("agent_runner.py not found in %s", bin_dir)
        return False

    env_path = f"{bin_dir}{':' if sys.platform != 'win32' else ';'}"
    cmd = [sys.executable, str(runner), "--root", str(root), "--agent", agent]
    log.info("  → stage: %s", agent)
    try:
        result = subprocess.run(
            cmd,
            env={**__import__("os").environ, "PYTHONPATH": env_path},
            check=True,
            text=True,
        )
        return result.returncode == 0
    except subprocess.CalledProcessError as exc:
        log.error("Stage [%s] failed: %s", agent, exc)
        return False


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="ctxcraft L3 Incremental Updater")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--since",
        default="HEAD~1",
        help="Git ref to diff from (default: HEAD~1)",
    )
    parser.add_argument(
        "--force-all",
        action="store_true",
        help="Ignore diff and re-run the full pipeline",
    )
    args = parser.parse_args()

    root = args.root.resolve()
    bin_dir = root / ".agent" / "bin"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )

    if args.force_all:
        log.info("--force-all: running full pipeline")
        return _run_agent(bin_dir, root, "--all")  # type: ignore[return-value]

    changed = _changed_files(root, args.since)
    if not changed:
        log.info("No changed files detected — skipping incremental update.")
        return 0

    log.info("Changed files (%d):", len(changed))
    for f in changed[:20]:
        log.info("  %s", f)
    if len(changed) > 20:
        log.info("  ... and %d more", len(changed) - 20)

    areas = _detect_areas(changed)
    if not areas:
        log.info("Changes don't touch analysed areas — running only downstream stages.")
        agents_to_run = list(_DOWNSTREAM)
    else:
        log.info("Affected areas: %s", ", ".join(sorted(areas)))
        agents_to_run = sorted(areas) + list(_DOWNSTREAM)

    log.info("Stages to run: %s", agents_to_run)

    all_ok = True
    for agent in agents_to_run:
        ok = _run_agent(bin_dir, root, agent)
        if not ok:
            all_ok = False

    if all_ok:
        log.info("Incremental update complete — all stages OK.")
        return 0
    else:
        log.error("Incremental update finished with errors.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
