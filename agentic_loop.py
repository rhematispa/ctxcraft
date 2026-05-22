"""
L6 — Agentic Loop
Generates the CI/CD integration files that make the scaffold self-maintaining.
Zero LLM cost — pure template generation.

Outputs (written to the project root):
  .github/workflows/ctxcraft.yml   — GitHub Actions: auto-update on push
  .ctxcraft.mk                     — Makefile include with all targets
  .git/hooks/pre-push                 — lightweight pre-push guard

All files are idempotent (safe to re-run).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from config import Settings

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# GitHub Actions workflow
# ---------------------------------------------------------------------------

_GH_WORKFLOW = """\
# ctxcraft — Auto Context Update
# Triggered on every push to main/develop.
# Runs incremental.py, then commits updated context files.
#
# Required secret: GEMINI_API_KEY  (or ANTHROPIC_API_KEY)
# Optional:        LLM_MODEL       (default: gemini-2.5-flash)

name: ctxcraft-context-update

on:
  push:
    branches: [main, master, develop]
  schedule:
    - cron: '0 3 * * 1'   # Full rebuild every Monday 03:00 UTC
  workflow_dispatch:       # Manual trigger from GitHub UI

permissions:
  contents: write

jobs:
  update-context:
    runs-on: ubuntu-latest
    timeout-minutes: 15

    steps:
      - name: Checkout (depth 2 for incremental diff)
        uses: actions/checkout@v4
        with:
          fetch-depth: 2
          token: ${{ secrets.GITHUB_TOKEN }}

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'
          cache: pip

      - name: Install dependencies
        run: |
          pip install -q google-genai python-dotenv
          # If using Anthropic: pip install -q anthropic python-dotenv

      - name: Run incremental context update
        env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          # ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          LLM_MODEL: ${{ vars.CTXCRAFT_MODEL || 'gemini-2.5-flash' }}
        run: |
          PYTHONPATH=".agent/bin" python .agent/bin/incremental.py --root .

      - name: Run full rebuild (scheduled only)
        if: github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'
        env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          LLM_MODEL: ${{ vars.CTXCRAFT_MODEL || 'gemini-2.5-flash' }}
        run: |
          PYTHONPATH=".agent/bin" python .agent/bin/agent_runner.py --root . --all

      - name: Commit updated context
        run: |
          git config user.name  "ctxcraft[bot]"
          git config user.email "ctxcraft@noreply.github.com"
          git add \\
            CLAUDE.md GEMINI.md \\
            .cursorrules .clinerules .windsurfrules \\
            .github/copilot-instructions.md \\
            .agent/compressed/ \\
            .agent/tasks/TASK_QUEUE.md \\
            .agent/runs/ \\
            2>/dev/null || true
          git diff --staged --quiet || \\
            git commit -m "chore(context): auto-update AI context [skip ci]"
          git push
"""

# ---------------------------------------------------------------------------
# Makefile include (.ctxcraft.mk)
# ---------------------------------------------------------------------------

_MAKEFILE_INCLUDE = """\
# ctxcraft — AI Context Targets
# Include in your Makefile: include .ctxcraft.mk
#
# Usage:
#   make context          → Full pipeline (analysis + IDE files)
#   make context-refresh  → Backup .agent/ and regenerate from scratch
#   make context-update   → Incremental update (changed files only)
#   make context-validate → L2 confidence check only
#   make context-ide      → Regenerate IDE files only
#   make context-status   → Show last run summary

CTXCRAFT_BIN      ?= .agent/bin
CTXCRAFT_ROOT     ?= $(shell pwd)
CTXCRAFT_SCAFFOLD ?= $(CTXCRAFT_ROOT)/ctxcraft
PYTHON            ?= python3

.PHONY: context context-refresh context-update context-validate context-ide \
        context-status context-profile context-index

context: ## Full pipeline — analyze repo + generate all IDE context files
	@echo "Running ctxcraft full pipeline..."
	PYTHONPATH="$(CTXCRAFT_BIN)" $(PYTHON) $(CTXCRAFT_BIN)/agent_runner.py \
	  --root $(CTXCRAFT_ROOT) --all

context-refresh: ## Backup .agent/ → .agent-bkp/ (or timestamped) then regenerate
	@if [ -d .agent ]; then \
	  BKP=".agent-bkp"; \
	  if [ -d "$$BKP" ]; then BKP=".agent-bkp-$$(date +%Y%m%d-%H%M%S)"; fi; \
	  mv .agent "$$BKP" && echo "[INFO] Backed up → $$BKP"; \
	fi
	@bash $(CTXCRAFT_SCAFFOLD)/bootstrap.sh $(CTXCRAFT_ROOT)

context-update: ## Incremental update — re-run only changed-area agents
	@echo "Running incremental context update..."
	PYTHONPATH="$(CTXCRAFT_BIN)" $(PYTHON) $(CTXCRAFT_BIN)/incremental.py \
	  --root $(CTXCRAFT_ROOT)

context-validate: ## L2 confidence report — verify MASTER_CONTEXT claims
	@echo "Running confidence validator..."
	PYTHONPATH="$(CTXCRAFT_BIN)" $(PYTHON) $(CTXCRAFT_BIN)/agent_runner.py \
	  --root $(CTXCRAFT_ROOT) --agent validate

context-ide: ## Regenerate IDE files from existing MASTER_CONTEXT
	@echo "Regenerating IDE config files..."
	PYTHONPATH="$(CTXCRAFT_BIN)" $(PYTHON) $(CTXCRAFT_BIN)/agent_runner.py \
	  --root $(CTXCRAFT_ROOT) --agent ide

context-profile: ## L5 code profile — static analysis, zero LLM cost
	@echo "Running code profiler..."
	PYTHONPATH="$(CTXCRAFT_BIN)" $(PYTHON) $(CTXCRAFT_BIN)/agent_runner.py \
	  --root $(CTXCRAFT_ROOT) --agent code_profile

context-index: ## L4 semantic index — symbol map + domain concepts
	@echo "Running semantic indexer..."
	PYTHONPATH="$(CTXCRAFT_BIN)" $(PYTHON) $(CTXCRAFT_BIN)/agent_runner.py \
	  --root $(CTXCRAFT_ROOT) --agent semantic_index

context-status: ## Show last run summary
	@cat .agent/runs/RUN_SUMMARY.md 2>/dev/null || echo "No run summary found."
"""

# ---------------------------------------------------------------------------
# Pre-push hook
# ---------------------------------------------------------------------------

_PRE_PUSH_HOOK = """\
#!/usr/bin/env bash
# ctxcraft pre-push hook
# Checks if context files are stale (MASTER_CONTEXT.md > 7 days old).
# Does NOT block the push — only warns.

MASTER="$(git rev-parse --show-toplevel)/.agent/compressed/MASTER_CONTEXT.md"

if [[ ! -f "$MASTER" ]]; then
  echo "[ctxcraft] No MASTER_CONTEXT.md found. Run: make context" >&2
  exit 0  # non-blocking
fi

# Check age in seconds
MTIME=$(stat -f "%m" "$MASTER" 2>/dev/null || stat -c "%Y" "$MASTER" 2>/dev/null)
NOW=$(date +%s)
AGE=$(( NOW - MTIME ))
MAX_AGE=$(( 7 * 24 * 3600 ))  # 7 days

if [[ $AGE -gt $MAX_AGE ]]; then
  DAYS=$(( AGE / 86400 ))
  echo ""
  echo "┌────────────────────────────────────────────────┐"
  echo "│ [ctxcraft] Context is ${DAYS} days old.           │"
  echo "│ Run: make context-update  to refresh.          │"
  echo "└────────────────────────────────────────────────┘"
  echo ""
fi

exit 0  # always non-blocking
"""

# ---------------------------------------------------------------------------
# Deployer
# ---------------------------------------------------------------------------

@dataclass
class AgenticLoop:
    settings: Settings

    def deploy(self) -> dict[str, str]:
        """Write all agentic loop files. Returns {path: status}."""
        root = self.settings.root
        results: dict[str, str] = {}

        # 1. GitHub Actions workflow
        workflow_path = root / ".github" / "workflows" / "ctxcraft.yml"
        results[str(workflow_path.relative_to(root))] = self._write(
            workflow_path, _GH_WORKFLOW
        )

        # 2. Makefile include
        mk_path = root / ".ctxcraft.mk"
        results[".ctxcraft.mk"] = self._write(mk_path, _MAKEFILE_INCLUDE)

        # Offer Makefile integration hint
        makefile = root / "Makefile"
        if makefile.exists():
            content = makefile.read_text(encoding="utf-8")
            include_line = "include .ctxcraft.mk"
            if include_line not in content:
                with makefile.open("a", encoding="utf-8") as f:
                    f.write(f"\n# ctxcraft AI context targets\n{include_line}\n")
                results["Makefile"] = "OK (include appended)"
                log.info("L6 — appended include to existing Makefile")
        else:
            results["Makefile"] = "SKIP (no Makefile found — use .ctxcraft.mk directly)"

        # 3. Pre-push hook
        hook_path = root / ".git" / "hooks" / "pre-push"
        if (root / ".git" / "hooks").is_dir():
            results[".git/hooks/pre-push"] = self._write(hook_path, _PRE_PUSH_HOOK, executable=True)
        else:
            results[".git/hooks/pre-push"] = "SKIP (no .git/hooks dir)"

        # 4. Write AGENTIC_SETUP.md — onboarding doc
        setup_md = self._build_setup_doc(root)
        setup_path = self.settings.agent_dir / "AGENTIC_SETUP.md"
        results[".agent/AGENTIC_SETUP.md"] = self._write(setup_path, setup_md)

        return results

    @staticmethod
    def _write(path: Path, content: str, executable: bool = False) -> str:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            if executable:
                path.chmod(path.stat().st_mode | 0o111)
            log.info("L6 — wrote %s", path.name)
            return "OK"
        except Exception as exc:
            log.error("L6 — failed to write %s: %s", path, exc)
            return f"FAIL: {exc}"

    @staticmethod
    def _build_setup_doc(root: Path) -> str:
        provider = os.getenv("LLM_PROVIDER", "gemini")
        key_var  = "ANTHROPIC_API_KEY" if provider == "anthropic" else "GEMINI_API_KEY"
        return f"""\
# ctxcraft — Agentic Setup

## Quick commands

```bash
# Full pipeline (first time or after major changes)
make context

# After git pull / merge (incremental, ~90% cheaper)
make context-update

# Verify context accuracy
make context-validate

# Regenerate IDE files only (cheapest)
make context-ide
```

## GitHub Actions setup

1. Go to **Settings → Secrets → Actions**
2. Add secret: `{key_var}` = your API key
3. Push to `main` — the workflow auto-runs

## Cost guide

| Command | LLM calls | Approx cost |
|---------|-----------|-------------|
| `make context` (full, flash) | 7-9 | ~$0.05 |
| `make context` (full, pro) | 7-9 | ~$0.40 |
| `make context-update` | 1-3 | ~$0.005 |
| `make context-validate` | 1 | ~$0.002 |
| `make context-ide` | 4 | ~$0.01 |
| `make context-profile` | 0 | free |

## Files generated

| File | Purpose |
|------|---------|
| `CLAUDE.md` | Claude Code context |
| `GEMINI.md` | Gemini Code Assist |
| `.cursorrules` | Cursor |
| `.cursor/rules/project.mdc` | Cursor (MDC format) |
| `.clinerules` | Cline |
| `.windsurfrules` | Windsurf |
| `.github/copilot-instructions.md` | GitHub Copilot |
| `.agent/compressed/MASTER_CONTEXT.md` | Compressed master context |
| `.agent/compressed/SEMANTIC_INDEX.md` | L4 symbol map |
| `.agent/compressed/CODE_PROFILE.md` | L5 code health |
| `.agent/runs/CONFIDENCE_REPORT.md` | L2 confidence score |
| `.agent/tasks/TASK_QUEUE.md` | Engineering backlog |
"""
