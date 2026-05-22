#!/usr/bin/env bash
set -euo pipefail

# ---------------------------------------------------------------------------
# ctxcraft — bootstrap.sh
# Usage:
#   GEMINI_API_KEY=xxx bash bootstrap.sh /path/to/project
#   ANTHROPIC_API_KEY=xxx bash bootstrap.sh /path/to/project
#   GEMINI_API_KEY=xxx bash bootstrap.sh /path/to/project --idea "My SaaS idea"
#   bash bootstrap.sh /path/to/project --agent ide       # re-run only IDE step
#   bash bootstrap.sh /path/to/project --skip-run        # setup only, no LLM calls
#
# Inception Mode (auto):
#   If the target directory has no meaningful code, Inception Mode activates.
#   The script will ask for a project idea interactively (or use --idea flag).
# ---------------------------------------------------------------------------

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_ROOT="${1:-$(pwd)}"
AGENT_ARG="${2:-}"  # e.g. --agent backend | --all | --skip-run | --idea "..."
IDEA_ARG=""

# Parse --idea "..." from any positional argument
for i in "$@"; do
  if [[ "${PREV_ARG:-}" == "--idea" ]]; then
    IDEA_ARG="$i"
  fi
  PREV_ARG="$i"
done

# --- Colors ---
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; BOLD='\033[1m'; RESET='\033[0m'

info()    { echo -e "${CYAN}[INFO]${RESET} $*"; }
success() { echo -e "${GREEN}[OK]${RESET}  $*"; }
warn()    { echo -e "${YELLOW}[WARN]${RESET} $*"; }
error()   { echo -e "${RED}[ERROR]${RESET} $*" >&2; }
header()  { echo -e "\n${BOLD}${CYAN}$*${RESET}\n"; }

# ---------------------------------------------------------------------------
# Validate target directory
# ---------------------------------------------------------------------------
if [[ ! -d "${TARGET_ROOT}" ]]; then
  mkdir -p "${TARGET_ROOT}"
fi

TARGET_ROOT="$(cd "${TARGET_ROOT}" && pwd)"

header "ctxcraft"
info "Target project: ${TARGET_ROOT}"

# ---------------------------------------------------------------------------
# Auto-detect provider
# ---------------------------------------------------------------------------
if [[ -n "${ANTHROPIC_API_KEY:-}" ]]; then
  PROVIDER="anthropic"
  success "Provider: Anthropic (claude-sonnet-4-6)"
elif [[ -n "${GEMINI_API_KEY:-}" || -n "${GOOGLE_API_KEY:-}" ]]; then
  PROVIDER="gemini"
  success "Provider: Gemini (gemini-2.5-flash)"
else
  PROVIDER=""
  warn "No API key detected. Bootstrap will run in setup-only mode."
  warn "Set GEMINI_API_KEY or ANTHROPIC_API_KEY to run the pipeline."
fi

export LLM_PROVIDER="${LLM_PROVIDER:-${PROVIDER}}"

# ---------------------------------------------------------------------------
# Python version check
# ---------------------------------------------------------------------------
PYTHON_BIN=""
for candidate in python3 python; do
  if command -v "$candidate" &>/dev/null; then
    VERSION="$($candidate --version 2>&1 | grep -oE '[0-9]+\.[0-9]+')"
    MAJOR="${VERSION%%.*}"; MINOR="${VERSION##*.}"
    if [[ "$MAJOR" -ge 3 && "$MINOR" -ge 10 ]]; then
      PYTHON_BIN="$candidate"
      break
    fi
  fi
done

if [[ -z "$PYTHON_BIN" ]]; then
  error "Python 3.10+ is required. Please install it first."
  exit 1
fi
success "Python: $($PYTHON_BIN --version)"

# ---------------------------------------------------------------------------
# Create .agent/ workspace
# ---------------------------------------------------------------------------
TARGET_AGENT_DIR="${TARGET_ROOT}/.agent"

info "Setting up .agent/ workspace..."
# Preserve LLM-generated content across re-runs (context/, compressed/, tasks/)
_PRESERVED_CONTEXT=""
_PRESERVED_COMPRESSED=""
_PRESERVED_TASKS=""
_PRESERVED_RUNS=""
if [[ -d "${TARGET_AGENT_DIR}" ]]; then
  [[ -d "${TARGET_AGENT_DIR}/context"    ]] && _PRESERVED_CONTEXT=$(mktemp -d)    && cp -r "${TARGET_AGENT_DIR}/context/."    "$_PRESERVED_CONTEXT/"
  [[ -d "${TARGET_AGENT_DIR}/compressed" ]] && _PRESERVED_COMPRESSED=$(mktemp -d) && cp -r "${TARGET_AGENT_DIR}/compressed/." "$_PRESERVED_COMPRESSED/"
  [[ -d "${TARGET_AGENT_DIR}/tasks"      ]] && _PRESERVED_TASKS=$(mktemp -d)      && cp -r "${TARGET_AGENT_DIR}/tasks/."      "$_PRESERVED_TASKS/"
  [[ -d "${TARGET_AGENT_DIR}/runs"       ]] && _PRESERVED_RUNS=$(mktemp -d)       && cp -r "${TARGET_AGENT_DIR}/runs/."       "$_PRESERVED_RUNS/"
  info "Removing existing .agent/ workspace..."
  rm -rf "${TARGET_AGENT_DIR}"
fi

mkdir -p "${TARGET_AGENT_DIR}"/{bin,rules,context,compressed,tasks,runs,logs}

# Restore preserved LLM content
[[ -n "$_PRESERVED_CONTEXT"    ]] && cp -r "$_PRESERVED_CONTEXT/."    "${TARGET_AGENT_DIR}/context/"    && rm -rf "$_PRESERVED_CONTEXT"
[[ -n "$_PRESERVED_COMPRESSED" ]] && cp -r "$_PRESERVED_COMPRESSED/." "${TARGET_AGENT_DIR}/compressed/" && rm -rf "$_PRESERVED_COMPRESSED"
[[ -n "$_PRESERVED_TASKS"      ]] && cp -r "$_PRESERVED_TASKS/."      "${TARGET_AGENT_DIR}/tasks/"      && rm -rf "$_PRESERVED_TASKS"
[[ -n "$_PRESERVED_RUNS"       ]] && cp -r "$_PRESERVED_RUNS/."       "${TARGET_AGENT_DIR}/runs/"       && rm -rf "$_PRESERVED_RUNS"

# ---------------------------------------------------------------------------
# Copy runtime scripts
# ---------------------------------------------------------------------------
for script in config.py llm_provider.py compression_engine.py task_planner.py ide_generator.py validator.py incremental.py inception.py semantic_indexer.py code_profiler.py agentic_loop.py agent_runner.py; do
  if [[ -f "${SCRIPT_DIR}/${script}" ]]; then
    cp "${SCRIPT_DIR}/${script}" "${TARGET_AGENT_DIR}/bin/${script}"
  else
    error "Missing scaffold file: ${script}"
    exit 1
  fi
done
success "Runtime scripts installed → .agent/bin/"

# ---------------------------------------------------------------------------
# Install L3 git hook (post-merge incremental updater)
# ---------------------------------------------------------------------------
HOOKS_DIR="${TARGET_ROOT}/.git/hooks"
if [[ -d "${HOOKS_DIR}" ]]; then
  HOOK_FILE="${HOOKS_DIR}/post-merge"
  cat > "${HOOK_FILE}" <<HOOK_EOF
#!/usr/bin/env bash
# ctxcraft L3 — incremental context update on git merge/pull
PYTHONPATH="\$(git rev-parse --show-toplevel)/.agent/bin" \\
  python "\$(git rev-parse --show-toplevel)/.agent/bin/incremental.py" \\
    --root "\$(git rev-parse --show-toplevel)"
HOOK_EOF
  chmod +x "${HOOK_FILE}"
  success "L3 git hook installed → .git/hooks/post-merge"
else
  warn "No .git/hooks dir found — skipping L3 hook installation."
fi

# ---------------------------------------------------------------------------
# Write .env.example
# ---------------------------------------------------------------------------
cat > "${TARGET_AGENT_DIR}/.env.example" <<'EOF'
# Provider selection (gemini | anthropic)
LLM_PROVIDER=gemini

# API Keys — set only the one for your provider
GEMINI_API_KEY=your_gemini_key_here
ANTHROPIC_API_KEY=your_anthropic_key_here

# Model override (optional — auto-selected based on provider if blank)
# LLM_MODEL=gemini-2.5-flash
# LLM_MODEL=claude-sonnet-4-6

# Analysis tuning
TEMPERATURE=0.2
MAX_INPUT_BYTES=60000

# IDE file generation (comma-separated: claude,cursor,cline,windsurf,copilot)
IDE_TARGETS=claude,cursor,cline,windsurf,copilot
EOF

# ---------------------------------------------------------------------------
# Write GLOBAL_RULES.md — loaded by agent_runner at runtime
# ---------------------------------------------------------------------------
cat > "${TARGET_AGENT_DIR}/rules/GLOBAL_RULES.md" <<'EOF'
# GLOBAL RULES

- Stateless agents only. Never rely on conversation memory.
- Persist all outputs as markdown files.
- Use UNKNOWN when evidence is missing — never invent.
- Prefer compact bullet lists over long prose.
- Avoid duplicating context already present in upstream outputs.
- Never scan or analyze generated folders (.agent/, dist/, node_modules/).
- All analysis must be grounded in file evidence from the repository.
EOF

cat > "${TARGET_AGENT_DIR}/rules/TOKEN_OPTIMIZATION.md" <<'EOF'
# TOKEN OPTIMIZATION

## Analysis Priority Order
1. Architecture and system boundaries
2. Security and data integrity risks
3. Data flows and request lifecycle
4. External dependencies and integrations
5. Technical debt and refactoring opportunities

## Stop Conditions
Stop expanding analysis when:
- The architecture is clearly understood
- Major modules and their responsibilities are identified
- Downstream agents have enough context to continue

## Compression Strategy
- Group similar findings into patterns
- Compress repetitive or boilerplate information
- Avoid documenting every file individually
- Prefer diagrams (ASCII) over code blocks when possible
EOF

success "Rules written → .agent/rules/"

# ---------------------------------------------------------------------------
# Write .gitignore at project root (only if not exists)
# ---------------------------------------------------------------------------
GITIGNORE_PATH="${TARGET_ROOT}/.gitignore"
if [[ ! -f "${GITIGNORE_PATH}" ]]; then
  cat > "${GITIGNORE_PATH}" <<'EOF'
.env
.venv/
venv/
__pycache__/
*.pyc
.agent/runs/
.agent/logs/
.agent/cache/
EOF
  success "Created .gitignore"
else
  # Append .agent entries if missing
  if ! grep -q ".agent/runs/" "${GITIGNORE_PATH}"; then
    {
      echo ""
      echo "# ctxcraft scaffold"
      echo ".agent/runs/"
      echo ".agent/logs/"
    } >> "${GITIGNORE_PATH}"
    info "Appended .agent entries to existing .gitignore"
  fi
fi

# ---------------------------------------------------------------------------
# Install Python dependencies
# ---------------------------------------------------------------------------
if [[ -z "${SKIP_PIP_INSTALL:-}" ]]; then
  info "Installing Python dependencies..."
  if [[ "${PROVIDER}" == "anthropic" ]]; then
    "$PYTHON_BIN" -m pip install -q -U anthropic python-dotenv
  else
    "$PYTHON_BIN" -m pip install -q -U google-genai python-dotenv
  fi
  success "Dependencies installed."
fi

# ---------------------------------------------------------------------------
# Run pipeline
# ---------------------------------------------------------------------------
if [[ "${AGENT_ARG}" == "--skip-run" ]]; then
  warn "Skipping pipeline run (--skip-run)."
  echo ""
  echo -e "${BOLD}Setup complete.${RESET}"
  echo "Run manually:"
  echo "  PYTHONPATH=\"${TARGET_AGENT_DIR}/bin\" \\"
  echo "    $PYTHON_BIN \"${TARGET_AGENT_DIR}/bin/agent_runner.py\" --root \"${TARGET_ROOT}\" --all"
  exit 0
fi

if [[ -z "${PROVIDER}" ]]; then
  warn "No API key — skipping pipeline. Set GEMINI_API_KEY or ANTHROPIC_API_KEY and re-run."
  exit 0
fi

RUN_FLAGS="--all"
if [[ "${AGENT_ARG}" == --agent* ]]; then
  RUN_FLAGS="${AGENT_ARG}"
fi

# Pass --idea flag if provided
if [[ -n "${IDEA_ARG}" ]]; then
  RUN_FLAGS="${RUN_FLAGS} --idea ${IDEA_ARG@Q}"
fi

info "Starting pipeline (${RUN_FLAGS})..."
PYTHONPATH="${TARGET_AGENT_DIR}/bin${PYTHONPATH:+:${PYTHONPATH}}" \
  "$PYTHON_BIN" "${TARGET_AGENT_DIR}/bin/agent_runner.py" \
    --root "${TARGET_ROOT}" \
    ${RUN_FLAGS}

EXIT_CODE=$?

echo ""
if [[ $EXIT_CODE -eq 0 ]]; then
  header "Pipeline complete ✓"
  echo -e "  ${GREEN}CLAUDE.md${RESET}                               ← L1 Claude Code"
  echo -e "  ${GREEN}GEMINI.md${RESET}                               ← L1 Gemini Code Assist"
  echo -e "  ${GREEN}.cursorrules / .clinerules / .windsurfrules${RESET} ← L1 Cursor·Cline·Windsurf"
  echo -e "  ${GREEN}.cursor/rules/project.mdc${RESET}              ← L1 Cursor MDC format"
  echo -e "  ${GREEN}.github/copilot-instructions.md${RESET}         ← L1 GitHub Copilot"
  echo -e "  ${GREEN}.agent/tasks/TASK_QUEUE.md${RESET}              ← L1 Engineering backlog"
  echo -e "  ${GREEN}.agent/runs/CONFIDENCE_REPORT.md${RESET}        ← L2 Confidence score"
  echo -e "  ${GREEN}.agent/compressed/SEMANTIC_INDEX.md${RESET}     ← L4 Symbol map"
  echo -e "  ${GREEN}.agent/compressed/CODE_PROFILE.md${RESET}       ← L5 Code health"
  echo -e "  ${GREEN}.agent/STARTER_PROMPT.md${RESET}                ← Ready-to-paste IDE starter prompt"
  echo -e "  ${GREEN}.github/workflows/ctxcraft.yml${RESET}        ← L6 GitHub Actions"
  echo -e "  ${GREEN}.ctxcraft.mk${RESET}                         ← L6 Makefile targets"
  echo ""
  echo -e "  Project root: ${BOLD}${TARGET_ROOT}${RESET}"
else
  error "Pipeline finished with errors. Check .agent/logs/ for details."
fi

exit $EXIT_CODE
