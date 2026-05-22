from __future__ import annotations

import argparse
import concurrent.futures as cf
import logging
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from agentic_loop import AgenticLoop
from code_profiler import CodeProfiler
from compression_engine import CompressionEngine
from config import BACKEND_HINTS, DEVOPS_HINTS, FRONTEND_HINTS, IGNORE_DIRS, IGNORE_FILE_SUBSTRINGS, Settings
from ide_generator import IdeGenerator
from inception import InceptionAgent, is_empty_project
from llm_provider import build_provider
from semantic_indexer import SemanticIndexer
from task_planner import TaskPlanner
from validator import ConfidenceValidator

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def _setup_logging(logs_dir: Path) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    log_file = logs_dir / f"run_{ts}.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Agent prompts
# ---------------------------------------------------------------------------

_DISCOVERY_SYSTEM = (
    "You are the Discovery Agent. "
    "You analyze a repository and produce a compact, high-value overview. "
    "Be precise. Use UNKNOWN for missing evidence."
)

_ARCHITECTURE_SYSTEM = (
    "You are the Architecture Agent. "
    "You extract architecture patterns, module boundaries, request lifecycle, "
    "coupling, cohesion, scalability, and risks."
)

_BACKEND_SYSTEM = (
    "You are the Backend Agent. "
    "You analyze backend APIs, services, data access, authentication, "
    "queues, jobs, error handling, and security."
)

_FRONTEND_SYSTEM = (
    "You are the Frontend Agent. "
    "You analyze UI architecture, routing, state management, rendering strategy, "
    "accessibility, performance, and frontend security."
)

_DEVOPS_SYSTEM = (
    "You are the DevOps and Security Agent. "
    "You analyze Docker, CI/CD, secrets, cloud infra, observability, IAM, "
    "and infrastructure risks."
)

_DISCOVERY_PROMPT = """\
Analyze this repository and produce PROJECT_OVERVIEW.md.

Required sections:
- Executive Summary
- Project Goals
- Technology Stack
- Repository Structure
- Main Modules
- Architecture Overview
- API Overview
- Data Layer Overview
- Infrastructure Overview
- Authentication & Security
- Risks
- Technical Debt
- Unknown Areas
- Recommendations For Next Agents

Rules:
- Be compact. Use bullets.
- No large code blocks.
- Mark missing evidence as UNKNOWN.

REPOSITORY_DIGEST:
{bundle}
"""

_ARCHITECTURE_PROMPT = """\
Analyze architecture-relevant files and produce ARCHITECTURE.md.

Required sections:
- System Architecture
- Module Relationships
- Request Lifecycle
- Dependency Graph
- Scalability Analysis
- Maintainability Analysis
- Bottlenecks
- Technical Risks
- Recommended Improvements

Rules:
- Focus on structure, not implementation details.
- Be compact. Avoid re-describing the whole repo.

CONTEXT:
{bundle}
"""

_BACKEND_PROMPT = """\
Analyze backend-relevant files and produce BACKEND_ANALYSIS.md.

Required sections:
- Backend Architecture
- API Design
- Authentication & Authorization
- Data Access Patterns
- Queue / Job Processing
- Error Handling Strategy
- Security Analysis
- Performance Risks
- Scalability Risks
- Technical Debt
- Refactoring Opportunities

Rules:
- Group similar patterns. Avoid endpoint-by-endpoint enumeration.

CONTEXT:
{bundle}
"""

_FRONTEND_PROMPT = """\
Analyze frontend-relevant files and produce FRONTEND_ANALYSIS.md.

Required sections:
- Frontend Architecture
- Component Organization
- State Flow
- Rendering Strategy
- Accessibility
- Performance Analysis
- UX Risks
- Technical Debt
- Recommendations

Rules:
- Avoid enumerating every component. Focus on patterns.

CONTEXT:
{bundle}
"""

_DEVOPS_PROMPT = """\
Analyze infrastructure and deployment files and produce DEVOPS_SECURITY.md.

Required sections:
- Infrastructure Overview
- Deployment Strategy
- CI/CD Pipeline
- Secret Management
- Security Risks
- Scalability Risks
- Observability Gaps
- Recommended Improvements

Rules:
- Stay operationally focused. Use UNKNOWN when evidence is missing.

CONTEXT:
{bundle}
"""

# ---------------------------------------------------------------------------
# File utilities
# ---------------------------------------------------------------------------

TEXT_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", ".sh", ".bash", ".zsh",
    ".go", ".rs", ".java", ".kt", ".kts", ".cs", ".rb", ".php", ".swift",
    ".sql", ".graphql", ".gql", ".xml", ".html", ".htm", ".css", ".scss",
    ".less", ".env", ".dockerfile", ".lock", ".gradle", ".properties",
})


def _safe_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.strip() + "\n", encoding="utf-8")


def _read_text(path: Path) -> str:
    if not path.exists() or not path.is_file():
        return ""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    if b"\x00" in data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _is_text_file(path: Path) -> bool:
    name = path.name.lower()
    if name in {"dockerfile", "makefile", "readme", "license", "justfile"}:
        return True
    if path.suffix.lower() in TEXT_EXTENSIONS:
        return True
    return name.startswith(".") and path.suffix == ""


def _iter_repo_files(root: Path) -> Iterable[Path]:
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in IGNORE_DIRS for part in path.parts):
            continue
        if any(s in path.name for s in IGNORE_FILE_SUBSTRINGS):
            continue
        yield path


def _matches_any(path: Path, hints: tuple[str, ...]) -> bool:
    p = str(path).lower()
    return any(h in p for h in hints)


# ---------------------------------------------------------------------------
# Bundle builders
# ---------------------------------------------------------------------------

_PRIORITY_NAMES = frozenset({
    "readme", "package.json", "pyproject.toml", "requirements.txt",
    "poetry.lock", "pnpm-lock.yaml", "package-lock.json", "yarn.lock",
    "dockerfile", "docker-compose", "compose.yml", "compose.yaml",
    "main.", "app.", "index.", "server.", "api.",
})


def _bundle_for_discovery(root: Path, max_bytes: int = 60_000) -> str:
    # Scale max_files and per-file char limit proportionally to budget
    max_files = min(300, max(120, max_bytes // 500))
    file_chars = min(10_000, max(4_000, max_bytes // 30))

    files = list(_iter_repo_files(root))
    files.sort(key=lambda p: (
        0 if any(n in p.name.lower() for n in _PRIORITY_NAMES) else 1,
        len(str(p)),
    ))

    chunks: list[str] = []
    selected: list[Path] = []
    total = 0

    for path in files:
        if len(selected) >= max_files:
            break
        if not _is_text_file(path):
            continue
        text = _read_text(path)
        if not text.strip():
            continue
        piece = f"## {path.relative_to(root)}\n\n{text[:file_chars]}\n"
        size = len(piece.encode("utf-8"))
        if total + size > max_bytes:
            continue
        total += size
        selected.append(path)
        chunks.append(piece)

    tree = "\n".join(str(p.relative_to(root)) for p in selected)
    return "FILE_TREE:\n" + tree + "\n\nFILES:\n\n" + "\n\n---\n\n".join(chunks)


def _bundle_for_agent(root: Path, agent: str, context_paths: list[Path], max_bytes: int = 40_000) -> str:
    file_chars = min(8_000, max(3_500, max_bytes // 20))
    bundles: list[str] = []
    total = 0

    for path in _iter_repo_files(root):
        rel_lower = str(path.relative_to(root)).lower()

        if agent == "backend" and not _matches_any(path, BACKEND_HINTS):
            continue
        if agent == "frontend" and not _matches_any(path, FRONTEND_HINTS):
            continue
        if agent == "devops" and not _matches_any(path, DEVOPS_HINTS):
            continue
        if agent == "architecture":
            arch_hints = (
                "readme", "docker", "compose", "helm", "terraform", "infra",
                "deploy", "package", "pyproject", "requirements", "tsconfig",
                "vite", "next", "app", "src",
            )
            if not any(x in rel_lower for x in arch_hints):
                continue

        if not _is_text_file(path):
            continue
        text = _read_text(path)
        if not text.strip():
            continue
        piece = f"## {path.relative_to(root)}\n\n{text[:file_chars]}\n"
        size = len(piece.encode("utf-8"))
        if total + size > max_bytes:
            continue
        total += size
        bundles.append(piece)

    context_blob = "\n\n".join(_read_text(p) for p in context_paths if p.exists())
    return "CONTEXT_FILES:\n\n" + context_blob + "\n\nREPO_FILES:\n\n" + "\n\n---\n\n".join(bundles)


# ---------------------------------------------------------------------------
# Agent execution
# ---------------------------------------------------------------------------

@dataclass
class AgentRun:
    name: str
    output_path: Path
    system: str
    prompt_template: str
    bundle: str


def _run_agent(provider, run: AgentRun) -> str:
    log.info("Running agent: %s", run.name)
    prompt = run.prompt_template.format(bundle=run.bundle)
    text = provider.generate(system=run.system, prompt=prompt)
    _safe_write(run.output_path, text)
    log.info("Agent complete: %s → %s", run.name, run.output_path.name)
    return text


def _load_rules(rules_dir: Path) -> str:
    """Load GLOBAL_RULES.md and TOKEN_OPTIMIZATION.md as extra system context."""
    parts: list[str] = []
    for md in sorted(rules_dir.glob("*.md")):
        content = _read_text(md)
        if content.strip():
            parts.append(content.strip())
    return "\n\n".join(parts)


def _build_system(base: str, rules: str) -> str:
    if rules:
        return f"{rules}\n\n---\n\n{base}"
    return base


# ---------------------------------------------------------------------------
# Starter Prompt Generator
# ---------------------------------------------------------------------------

_STARTER_PROMPT_SYSTEM = (
    "You generate concise, copy-paste-ready starter prompts for AI IDE assistants. "
    "Output only the prompt text — no preamble, no markdown headers, no explanation."
)

_STARTER_PROMPT_TEMPLATE = """\
Generate a STARTER PROMPT (140-180 words) a developer can paste into any AI IDE \
(Claude Code, Cursor, GitHub Copilot, Gemini Code Assist, Windsurf) to immediately \
start a productive session on this project.

The prompt must:
1. Open with one sentence: "I'm working on <project name>, <one-line description>."
2. List the core tech stack in one line (max 7 items).
3. Describe the key architecture pattern in 1-2 sentences.
4. List the top 3 current engineering priorities (from the task queue).
5. Close with: "Full context is in .agent/compressed/MASTER_CONTEXT.md — \
read it before answering architecture, security, or data-flow questions."

Be concrete. Use the real project name and real tech names. No placeholders.

---
MASTER_CONTEXT (excerpt):
{master_ctx}

---
TOP PRIORITIES (from TASK_QUEUE):
{task_queue}
"""


def _build_starter_prompt(settings: Settings, provider: Provider) -> str:
    master_path = settings.compressed_dir / "MASTER_CONTEXT.md"
    tasks_path = settings.tasks_dir / "TASK_QUEUE.md"

    master_ctx = _read_text(master_path)[:3500]
    task_queue = _read_text(tasks_path)[:900]

    prompt = _STARTER_PROMPT_TEMPLATE.format(
        master_ctx=master_ctx,
        task_queue=task_queue,
    )
    return provider.generate(system=_STARTER_PROMPT_SYSTEM, prompt=prompt)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

_ALL_SECONDARY = {"architecture", "backend", "frontend", "devops"}

VALID_AGENTS = {"discovery", "architecture", "backend", "frontend", "devops",
                "compress", "validate", "semantic_index", "code_profile",
                "tasks", "ide", "agentic_loop"}


_LLM_AGENTS = {"discovery", "architecture", "backend", "frontend", "devops",
               "compress", "tasks", "ide", "validate", "starter_prompt"}
_ZERO_COST_AGENTS = {"code_profile", "semantic_index", "agentic_loop"}


def run_pipeline(settings: Settings, agent_filter: str | None = None) -> dict[str, str]:
    provider = build_provider(settings)
    root = settings.root
    status: dict[str, str] = {}

    run_all = agent_filter is None
    needs_llm = run_all or agent_filter in _LLM_AGENTS
    llm_available = True

    # --- Pre-flight: verify API key only when LLM agents will run ---
    if needs_llm:
        try:
            log.info("Pre-flight API check...")
            provider.ping()
            log.info("Pre-flight OK.")
        except Exception as exc:
            msg = str(exc)
            is_quota = "429" in msg or "RESOURCE_EXHAUSTED" in msg or "spending cap" in msg
            if run_all:
                # Graceful degradation: run zero-cost agents even without API
                if is_quota:
                    log.warning("=" * 60)
                    log.warning("API QUOTA EXHAUSTED — LLM agents skipped.")
                    log.warning("Running zero-cost agents: code_profile, semantic_index, agentic_loop")
                    log.warning("To run full pipeline:")
                    log.warning("  1. Gemini: visit https://aistudio.google.com/spend to top up")
                    log.warning("  2. Switch provider: ANTHROPIC_API_KEY=xxx bash ctxcraft/bootstrap.sh .")
                    log.warning("=" * 60)
                else:
                    log.warning("API unavailable (%s) — running zero-cost agents only.", exc)
                llm_available = False
                status["preflight"] = f"WARN: {exc}"
            else:
                # Single LLM agent explicitly requested: abort
                if is_quota:
                    log.error("=" * 60)
                    log.error("API QUOTA EXHAUSTED — pipeline aborted.")
                    log.error("Your %s API has exceeded its quota or spending cap.", settings.provider.upper())
                    log.error("Options:")
                    log.error("  1. Gemini: visit https://aistudio.google.com/spend to top up")
                    log.error("  2. Switch provider: ANTHROPIC_API_KEY=xxx bash ctxcraft/bootstrap.sh .")
                    log.error("  3. Wait for monthly quota reset")
                    log.error("=" * 60)
                else:
                    log.error("Pre-flight API check failed: %s", exc)
                return {"preflight": f"FAIL: {exc}"}
    else:
        log.info("Zero-cost agent [%s] — skipping pre-flight API check.", agent_filter)
        llm_available = False

    rules = _load_rules(settings.rules_dir) if settings.rules_dir.exists() else ""

    overview_path = settings.context_dir / "PROJECT_OVERVIEW.md"
    master_context_path = settings.compressed_dir / "MASTER_CONTEXT.md"

    def _run(name: str, run: AgentRun) -> None:
        try:
            _run_agent(provider, run)
            status[name] = "OK"
        except Exception as exc:
            status[name] = f"FAIL: {exc}"
            log.error("Agent failed [%s]: %s", name, exc)

    max_bytes = settings.effective_max_bytes
    agent_bytes = int(max_bytes * 0.65)  # agents get 65% — rest is context_blob overhead
    log.info("Context budget: discovery=%dKB  agents=%dKB", max_bytes // 1024, agent_bytes // 1024)

    # --- Discovery (always runs first if requested) ---
    if llm_available and (run_all or agent_filter == "discovery"):
        _run("discovery", AgentRun(
            name="discovery",
            output_path=overview_path,
            system=_build_system(_DISCOVERY_SYSTEM, rules),
            prompt_template=_DISCOVERY_PROMPT,
            bundle=_bundle_for_discovery(root, max_bytes=max_bytes),
        ))

    # --- Parallel secondary agents ---
    secondary_names = (_ALL_SECONDARY if run_all else (
        {agent_filter} if agent_filter in _ALL_SECONDARY else set()
    )) if llm_available else set()

    if secondary_names:
        secondary_runs = {
            "architecture": AgentRun(
                name="architecture",
                output_path=settings.context_dir / "ARCHITECTURE.md",
                system=_build_system(_ARCHITECTURE_SYSTEM, rules),
                prompt_template=_ARCHITECTURE_PROMPT,
                bundle=_bundle_for_agent(root, "architecture", [overview_path], max_bytes=agent_bytes),
            ),
            "backend": AgentRun(
                name="backend",
                output_path=settings.context_dir / "BACKEND_ANALYSIS.md",
                system=_build_system(_BACKEND_SYSTEM, rules),
                prompt_template=_BACKEND_PROMPT,
                bundle=_bundle_for_agent(root, "backend", [overview_path], max_bytes=agent_bytes),
            ),
            "frontend": AgentRun(
                name="frontend",
                output_path=settings.context_dir / "FRONTEND_ANALYSIS.md",
                system=_build_system(_FRONTEND_SYSTEM, rules),
                prompt_template=_FRONTEND_PROMPT,
                bundle=_bundle_for_agent(root, "frontend", [overview_path], max_bytes=agent_bytes),
            ),
            "devops": AgentRun(
                name="devops",
                output_path=settings.context_dir / "DEVOPS_SECURITY.md",
                system=_build_system(_DEVOPS_SYSTEM, rules),
                prompt_template=_DEVOPS_PROMPT,
                bundle=_bundle_for_agent(root, "devops", [overview_path]),
            ),
        }

        with cf.ThreadPoolExecutor(max_workers=4) as executor:
            futures = {
                executor.submit(_run_agent, provider, run): name
                for name, run in secondary_runs.items()
                if name in secondary_names
            }
            for future in cf.as_completed(futures):
                name = futures[future]
                try:
                    future.result()
                    status[name] = "OK"
                except Exception as exc:
                    status[name] = f"FAIL: {exc}"
                    log.error("Agent failed [%s]: %s", name, exc)

    # --- Compression ---
    if llm_available and (run_all or agent_filter == "compress"):
        try:
            log.info("Running compression...")
            engine = CompressionEngine(settings, provider)
            ctx_files = [
                settings.context_dir / "PROJECT_OVERVIEW.md",
                settings.context_dir / "ARCHITECTURE.md",
                settings.context_dir / "BACKEND_ANALYSIS.md",
                settings.context_dir / "FRONTEND_ANALYSIS.md",
                settings.context_dir / "DEVOPS_SECURITY.md",
            ]
            master_text = engine.build_master_context(ctx_files)
            _safe_write(master_context_path, master_text)
            status["compress"] = "OK"
            log.info("Compression complete.")
        except Exception as exc:
            status["compress"] = f"FAIL: {exc}"
            log.error("Compression failed: %s", exc)

    # --- L2 Confidence Validation ---
    if llm_available and (run_all or agent_filter == "validate"):
        try:
            log.info("Running confidence validator (L2)...")
            validator = ConfidenceValidator(settings, provider)
            report = validator.validate(master_context_path)
            _safe_write(settings.runs_dir / "CONFIDENCE_REPORT.md", report)
            status["validate"] = "OK"
            log.info("Validation complete → runs/CONFIDENCE_REPORT.md")
        except Exception as exc:
            status["validate"] = f"FAIL: {exc}"
            log.error("Validation failed: %s", exc)

    # --- L4 + L5 in parallel (zero-cost — always run) ---
    run_l4 = run_all or agent_filter == "semantic_index"
    run_l5 = run_all or agent_filter == "code_profile"

    if run_l4 or run_l5:
        def _l4() -> None:
            log.info("Running semantic indexer (L4)...")
            indexer = SemanticIndexer(settings, provider)
            md_out, json_out = indexer.build()
            _safe_write(settings.compressed_dir / "SEMANTIC_INDEX.md", md_out)
            _safe_write(settings.compressed_dir / "SEMANTIC_INDEX.json", json_out)
            log.info("Semantic index complete.")

        def _l5() -> None:
            log.info("Running code profiler (L5)...")
            profiler = CodeProfiler(settings)
            profile = profiler.build()
            _safe_write(settings.compressed_dir / "CODE_PROFILE.md", profile)
            log.info("Code profile complete.")

        jobs: list = []
        if run_l4: jobs.append(("semantic_index", _l4))
        if run_l5: jobs.append(("code_profile",   _l5))

        with cf.ThreadPoolExecutor(max_workers=2) as executor:
            futures = {executor.submit(fn): name for name, fn in jobs}
            for future in cf.as_completed(futures):
                name = futures[future]
                try:
                    future.result()
                    status[name] = "OK"
                except Exception as exc:
                    status[name] = f"FAIL: {exc}"
                    log.error("Stage [%s] failed: %s", name, exc)

    # --- Task planning (LLM) ---
    if llm_available and (run_all or agent_filter == "tasks"):
        try:
            log.info("Running task planner...")
            planner = TaskPlanner(settings, provider)
            task_text = planner.build_task_queue(master_context_path)
            _safe_write(settings.tasks_dir / "TASK_QUEUE.md", task_text)
            status["tasks"] = "OK"
            log.info("Task planning complete.")
        except Exception as exc:
            status["tasks"] = f"FAIL: {exc}"
            log.error("Task planning failed: %s", exc)

    # --- IDE file generation (LLM) ---
    if llm_available and (run_all or agent_filter == "ide"):
        try:
            log.info("Generating IDE config files...")
            generator = IdeGenerator(settings, provider)
            ide_results = generator.generate(master_context_path)
            status["ide"] = "OK" if all(v == "OK" for v in ide_results.values()) else f"PARTIAL: {ide_results}"
        except Exception as exc:
            status["ide"] = f"FAIL: {exc}"
            log.error("IDE generation failed: %s", exc)

    # --- L6 Agentic Loop (zero-cost — always runs) ---
    if run_all or agent_filter == "agentic_loop":
        try:
            log.info("Deploying agentic loop (L6)...")
            loop = AgenticLoop(settings)
            loop_results = loop.deploy()
            failed_loop = [k for k, v in loop_results.items() if v.startswith("FAIL")]
            status["agentic_loop"] = "OK" if not failed_loop else f"PARTIAL: {failed_loop}"
            log.info("Agentic loop deployed.")
        except Exception as exc:
            status["agentic_loop"] = f"FAIL: {exc}"
            log.error("Agentic loop failed: %s", exc)

    # --- Starter Prompt (LLM — only when API available) ---
    if llm_available and run_all:
        try:
            prompt_text = _build_starter_prompt(settings, provider)
            _safe_write(settings.agent_dir / "STARTER_PROMPT.md", prompt_text)
            status["starter_prompt"] = "OK"
            log.info("Starter prompt written → .agent/STARTER_PROMPT.md")
        except Exception as exc:
            status["starter_prompt"] = f"FAIL: {exc}"
            log.error("Starter prompt generation failed: %s", exc)

    return status


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(
        description="ctxcraft agent runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Analyze existing project (full pipeline):
  python agent_runner.py --root /path/to/project --all

  # Inception mode (empty/new project):
  python agent_runner.py --root /path/to/new-project --all
  python agent_runner.py --root /path/to/new-project --all --idea "SaaS de gestion de flotas"

  # Run a single stage:
  python agent_runner.py --root /path/to/project --agent validate
  python agent_runner.py --root /path/to/project --agent ide
        """,
    )
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")
    parser.add_argument("--all", action="store_true", help="Run the full pipeline")
    parser.add_argument(
        "--agent",
        choices=sorted(VALID_AGENTS),
        help="Run only a specific agent stage",
    )
    parser.add_argument(
        "--idea",
        type=str,
        default="",
        help="Project idea for Inception Mode (skip interactive prompt)",
    )
    args = parser.parse_args()

    if not args.all and not args.agent:
        parser.error("Specify --all or --agent <name>")

    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    settings = Settings(root=root)
    _setup_logging(settings.logs_dir)

    log.info("=" * 60)
    log.info("ctxcraft")
    log.info("Root: %s", root)
    log.info("Provider: %s | Model: %s", settings.provider, settings.resolved_model)
    log.info("=" * 60)

    # --- Inception Mode (empty / new project) ---
    if args.all and is_empty_project(root):
        log.info("Empty project detected — switching to Inception Mode.")
        idea = args.idea.strip()
        if not idea:
            print("\n" + "=" * 60)
            print("  ANTIGRAVITY INCEPTION MODE")
            print("  No existing code found in this directory.")
            print("=" * 60)
            print("\nDescribe your project idea (en cualquier idioma):")
            print("Examples:")
            print('  "SaaS for managing truck fleets with real-time tracking"')
            print('  "CLI tool to bulk-resize images using async workers"')
            print('  "Multi-tenant API for hospital appointment scheduling"')
            print()
            try:
                idea = input("Your idea: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nAborted.")
                return 1

        if not idea:
            log.error("No project idea provided. Exiting.")
            return 1

        log.info("Inception idea: %s", idea[:120])
        provider = build_provider(settings)
        agent = InceptionAgent(settings, provider)
        status = agent.run(idea)

        ts = datetime.now(timezone.utc).isoformat()
        lines = [
            "# RUN SUMMARY (Inception Mode)",
            "",
            f"- Timestamp: {ts}",
            f"- Root: {root}",
            f"- Mode: inception",
            f"- Idea: {idea[:200]}",
            "",
            "## Output",
            "",
        ]
        for name, result in status.items():
            icon = "✓" if result == "OK" else "✗"
            lines.append(f"- {icon} {name}: {result}")

        settings.runs_dir.mkdir(parents=True, exist_ok=True)
        _safe_write(settings.runs_dir / "RUN_SUMMARY.md", "\n".join(lines))

        failed = [k for k, v in status.items() if not v.startswith("OK")]
        if failed:
            log.error("Inception finished with failures: %s", failed)
            return 1
        log.info("Inception complete. Open your IDE — CLAUDE.md is ready.")
        return 0

    # --- Normal pipeline ---
    agent_filter = None if args.all else args.agent
    status = run_pipeline(settings, agent_filter=agent_filter)

    # Write run summary
    ts = datetime.now(timezone.utc).isoformat()
    lines = [
        "# RUN SUMMARY",
        "",
        f"- Timestamp: {ts}",
        f"- Root: {root}",
        f"- Provider: {settings.provider}",
        f"- Model: {settings.resolved_model}",
        "",
        "## Agent Status",
        "",
    ]
    for name, result in status.items():
        if result == "OK":
            icon = "✓"
        elif result.startswith("WARN"):
            icon = "⚠"
        else:
            icon = "✗"
        lines.append(f"- {icon} {name}: {result}")

    _safe_write(settings.runs_dir / "RUN_SUMMARY.md", "\n".join(lines))

    # WARN entries (e.g. preflight quota) are not hard failures
    hard_failed = [k for k, v in status.items() if v.startswith("FAIL")]
    warned = [k for k, v in status.items() if v.startswith("WARN")]
    if hard_failed:
        log.error("Pipeline finished with failures: %s", hard_failed)
        return 1
    if warned:
        log.warning("Pipeline complete with warnings: %s — LLM agents skipped.", warned)
    else:
        log.info("Pipeline complete. All stages OK.")

    # Print starter prompt prominently
    starter_path = settings.agent_dir / "STARTER_PROMPT.md"
    if starter_path.exists():
        starter_text = starter_path.read_text(encoding="utf-8").strip()
        bar = "=" * 66
        print(f"\n{bar}")
        print("  STARTER PROMPT — paste this into any AI IDE chat to begin:")
        print(bar)
        print()
        print(starter_text)
        print()
        print(bar)
        print("  Saved: .agent/STARTER_PROMPT.md")
        print(bar)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
