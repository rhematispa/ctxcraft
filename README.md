<div align="center">

# ctxcraft

**One command. Any repo. Full AI context in under 10 minutes.**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](https://python.org)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Gemini](https://img.shields.io/badge/Gemini-2.5%20flash-orange?logo=google&logoColor=white)](https://aistudio.google.com)
[![Claude](https://img.shields.io/badge/Claude-Sonnet%204.6-blueviolet?logo=anthropic&logoColor=white)](https://console.anthropic.com)
[![Works with](https://img.shields.io/badge/works%20with-Claude%20%7C%20Cursor%20%7C%20Copilot%20%7C%20Gemini%20%7C%20Windsurf-8A2BE2)](https://github.com/rhematispa/ctxcraft)

</div>

---

## The problem

Every time you open an AI IDE — Claude Code, Cursor, GitHub Copilot, Gemini Code Assist — it knows **nothing** about your project. You waste the first 10–20 minutes of every session re-explaining architecture, conventions, risks, and priorities. Multiplied by your whole team. Every day.

## The solution

ctxcraft analyzes your entire codebase with a multi-agent LLM pipeline, compresses the knowledge into verified context files, and deploys them to every major AI IDE automatically. One command per project. Works once, helps every session.

```bash
GEMINI_API_KEY=your_key bash ctxcraft/bootstrap.sh /path/to/your/project
```

---

## Quick start

```bash
# 1. Clone ctxcraft (once, anywhere on your machine)
git clone https://github.com/rhematispa/ctxcraft

# 2. Point it at any project
cd /path/to/your/project

# Option A — Gemini (recommended, ~$0.05 per run)
GEMINI_API_KEY=your_key bash /path/to/ctxcraft/bootstrap.sh .

# Option B — Anthropic Claude (~$0.15 per run)
ANTHROPIC_API_KEY=your_key bash /path/to/ctxcraft/bootstrap.sh .
```

**That's it.** Your project now has full AI context deployed to all IDEs.

---

## What gets generated

```
your-project/
├── CLAUDE.md                          ← Claude Code (Anthropic)
├── GEMINI.md                          ← Gemini Code Assist (Google)
├── .cursorrules                       ← Cursor
├── .clinerules                        ← Cline
├── .windsurfrules                     ← Windsurf
├── .cursor/rules/project.mdc          ← Cursor MDC format
├── .github/
│   ├── copilot-instructions.md        ← GitHub Copilot
│   └── workflows/ctxcraft.yml         ← CI/CD: keeps context fresh on every push
├── .ctxcraft.mk                       ← Makefile targets (refresh, update, validate…)
└── .agent/
    ├── STARTER_PROMPT.md              ← Copy-paste IDE starter prompt (printed in terminal)
    ├── context/
    │   ├── PROJECT_OVERVIEW.md        ← Discovery: structure, languages, entrypoints
    │   ├── ARCHITECTURE.md            ← System design, patterns, boundaries
    │   ├── BACKEND_ANALYSIS.md        ← API contracts, data models, auth flows
    │   ├── FRONTEND_ANALYSIS.md       ← Components, state, routing
    │   └── DEVOPS_SECURITY.md         ← CI/CD, infra, secrets, risks
    ├── compressed/
    │   ├── MASTER_CONTEXT.md          ← Fused, compressed project knowledge
    │   ├── SEMANTIC_INDEX.md          ← Symbol map: classes, functions, endpoints
    │   └── CODE_PROFILE.md            ← Static analysis: LOC, coverage, health
    ├── tasks/
    │   └── TASK_QUEUE.md              ← Prioritized engineering backlog (P0 → P3)
    └── runs/
        ├── CONFIDENCE_REPORT.md       ← Claim verification score (0–100%)
        └── RUN_SUMMARY.md             ← Agent status per run
```

At the end of every successful run, ctxcraft prints a **STARTER PROMPT** in the terminal — paste it into any AI IDE chat to start working with full context immediately.

---

## IDE compatibility

| IDE / Tool | Auto-loaded config file | Format |
|---|---|---|
| **Claude Code** | `CLAUDE.md` | Markdown |
| **Cursor** | `.cursorrules`, `.cursor/rules/project.mdc` | Plain text + MDC |
| **GitHub Copilot** | `.github/copilot-instructions.md` | Markdown |
| **Cline** | `.clinerules` | Plain text |
| **Windsurf** | `.windsurfrules` | Plain text |
| **Gemini Code Assist** | `GEMINI.md` | Markdown |
| **Any AI (universal)** | `.agent/STARTER_PROMPT.md` | Copy-paste |

---

## LLM providers & cost

| Provider | Env var | Default model | Full pipeline | Incremental update |
|---|---|---|---|---|
| **Gemini** ⭐ | `GEMINI_API_KEY` | `gemini-2.5-flash` | ~$0.05 | ~$0.01 |
| **Anthropic** | `ANTHROPIC_API_KEY` | `claude-sonnet-4-6` | ~$0.15 | ~$0.03 |

Get your key:
- Gemini → https://aistudio.google.com/apikey (free tier available)
- Anthropic → https://console.anthropic.com/

Override the model: `LLM_MODEL=gemini-2.5-pro bash ctxcraft/bootstrap.sh .`

---

## Pipeline architecture

ctxcraft runs a 6-level multi-agent pipeline. Every agent is stateless and specialized:

```
Your repository
       │
       ▼
 ┌─────────────┐
 │ L1 DISCOVERY│  structure · languages · frameworks · entrypoints
 └──────┬──────┘
        │ (parallel, 4x speedup)
   ┌────┴─────────────────────┐
   ▼        ▼        ▼        ▼
 ARCH    BACKEND  FRONTEND  DEVOPS
   └────┬─────────────────────┘
        │
        ▼
 ┌──────────────┐
 │ L2 COMPRESS  │  fuses 5 analyses → MASTER_CONTEXT.md
 └──────┬───────┘
        │
        ▼
 ┌──────────────┐
 │ L2 VALIDATE  │  verifies every claim vs source files → confidence %
 └──────┬───────┘
        │ (parallel)
   ┌────┴──────────────┐
   ▼                   ▼
 L4 SEMANTIC         L5 PROFILE
 symbol map          static analysis
 28 endpoints        LOC, coverage
   └────┬──────────────┘
        │
        ▼
 ┌──────────────┐
 │ L1 TASKS     │  prioritized backlog P0→P3 from findings
 └──────┬───────┘
        │
        ▼
 ┌──────────────┐
 │ L1 IDE       │  generates CLAUDE.md, .cursorrules, Copilot… (all IDEs)
 └──────┬───────┘
        │
        ▼
 ┌──────────────┐
 │ L6 LOOP      │  installs CI/CD, Makefile targets, git hooks
 └──────┬───────┘
        │
        ▼
 ┌──────────────────┐
 │ STARTER PROMPT   │  printed in terminal + saved to .agent/STARTER_PROMPT.md
 └──────────────────┘
```

### Confidence scoring (L2 Validate)

After compression, the L2 validator extracts every factual claim from `MASTER_CONTEXT.md` and verifies each one against actual source files — deterministically, no LLM. You get a score like:

```
Overall Confidence: 90% [HIGH]
Verified: 47 / 52 claims
```

This guarantees the context your AI IDE reads is grounded in real code, not hallucinated summaries.

---

## Graceful degradation

If your API quota is exhausted, ctxcraft does **not** abort. It falls back to zero-cost agents automatically:

```bash
# Key exhausted → still runs code_profile + semantic_index + agentic_loop
# AND preserves existing context/ from the last successful run
GEMINI_API_KEY=exhausted_key bash ctxcraft/bootstrap.sh .

# Output:
# [WARNING] API QUOTA EXHAUSTED — LLM agents skipped.
# [WARNING] Running zero-cost agents: code_profile, semantic_index, agentic_loop
# Pipeline complete ✓   ← exit 0, all zero-cost output generated
```

Zero-cost agents never call an LLM:

| Agent | What it does | API cost |
|---|---|---|
| `code_profile` | LOC, language breakdown, module sizes, test coverage | $0 |
| `semantic_index` | Symbol map, endpoint catalog, dependency graph | $0 |
| `agentic_loop` | Writes CI/CD, Makefile targets, git hooks | $0 |

---

## Makefile integration

ctxcraft installs `.ctxcraft.mk` in your project. Add one line to your `Makefile`:

```makefile
include .ctxcraft.mk
```

Available targets:

```bash
make context           # full pipeline (analysis + IDE files)
make context-refresh   # backup .agent/ → .agent-bkp/ and regenerate from scratch
make context-update    # incremental update (only changed areas, ~90% cheaper)
make context-validate  # L2 confidence check only (~$0.002)
make context-ide       # regenerate IDE files from existing context (~$0.01)
make context-profile   # static analysis — zero LLM cost, always free
make context-index     # semantic index — zero LLM cost, always free
make context-status    # show last run summary
```

---

## CI/CD — keep context fresh automatically

ctxcraft installs `.github/workflows/ctxcraft.yml`, which:

- Runs **incremental update** on every push to `main` / `develop`
- Runs **full rebuild** weekly (Monday 03:00 UTC)
- Commits updated context files automatically with `ctxcraft[bot]`

Setup:

1. Add your API key to GitHub Secrets: `GEMINI_API_KEY` or `ANTHROPIC_API_KEY`
2. Set the model variable (optional): `CTXCRAFT_MODEL = gemini-2.5-flash`
3. Push — the workflow activates automatically

---

## Advanced usage

```bash
# Single-agent run (e.g. regenerate only code profile)
PYTHONPATH=".agent/bin" python3 .agent/bin/agent_runner.py --root . --agent code_profile

# Inception mode — analyze an idea before writing any code
GEMINI_API_KEY=your_key bash ctxcraft/bootstrap.sh /empty/dir --idea "SaaS for fleet management"

# Override model
LLM_MODEL=gemini-2.5-pro GEMINI_API_KEY=your_key bash ctxcraft/bootstrap.sh .

# Setup only (no LLM run)
bash ctxcraft/bootstrap.sh . --skip-run
```

---

## Requirements

- Python 3.10+
- `pip` (used to install `google-genai` or `anthropic` + `python-dotenv`)
- One API key: Gemini **or** Anthropic
- Git (optional — for post-merge hook and git-aware CI/CD)

No Docker. No Node.js. No databases. Runs anywhere Python runs.

---

## FAQ

**Does ctxcraft modify my source code?**
No. It only writes to: `CLAUDE.md`, `GEMINI.md`, `.cursorrules`, `.clinerules`, `.windsurfrules`, `.cursor/`, `.github/copilot-instructions.md`, `.github/workflows/ctxcraft.yml`, `.ctxcraft.mk`, and the `.agent/` folder.

**Can I commit `.agent/` to git?**
Commit `compressed/`, `tasks/`, and `runs/` — these are the AI context files your team benefits from. Exclude `runs/` logs and `logs/` with `.gitignore` (ctxcraft appends these entries automatically).

**What if my repo is private / sensitive?**
Your code is sent to the LLM provider you choose (Gemini or Anthropic) for analysis. Use your own API key — no data is stored by ctxcraft itself.

**How often should I refresh?**
Use `make context-update` (incremental, ~90% cheaper) after significant changes. Use `make context-refresh` after major refactors or architecture changes.

**Does it work on monorepos?**
Yes. The discovery agent identifies top-level modules and the secondary agents focus on the relevant areas. For very large monorepos, set `MAX_INPUT_BYTES=120000` to increase the context budget.

**What languages are supported?**
Any language with readable source files. The LLM handles the understanding. Static analysis (code_profile, semantic_index) has first-class support for TypeScript, JavaScript, Python, Java, Go, Rust, and Ruby.

---

## Contributing

Issues and PRs welcome. The main areas for contribution:

- **New IDE targets** — add a generator in `ide_generator.py`
- **New LLM providers** — implement `Provider` protocol in `llm_provider.py`
- **Language-specific analyzers** — extend `semantic_indexer.py`
- **New agents** — add to `agent_runner.py` pipeline

---

## License

MIT — use freely in any project, commercial or otherwise.

---

<div align="center">

Built by [rhematispa](https://github.com/rhematispa) · Powered by Gemini & Claude

</div>
