from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    root: Path
    provider: str = os.getenv("LLM_PROVIDER", "gemini").lower().strip()
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    anthropic_api_key: str | None = os.getenv("ANTHROPIC_API_KEY")
    model: str = os.getenv("LLM_MODEL", "")
    temperature: float = float(os.getenv("TEMPERATURE", "0.2"))
    max_input_bytes: int = int(os.getenv("MAX_INPUT_BYTES", "60000"))
    ide_targets: str = os.getenv("IDE_TARGETS", "claude,gemini,cursor,cline,windsurf,copilot")

    @property
    def api_key(self) -> str | None:
        if self.provider == "anthropic":
            return self.anthropic_api_key
        return self.gemini_api_key

    @property
    def resolved_model(self) -> str:
        if self.model:
            return self.model
        return {
            "gemini": "gemini-2.5-flash",
            "anthropic": "claude-sonnet-4-6",
        }.get(self.provider, "gemini-2.5-flash")

    @property
    def is_pro_model(self) -> bool:
        m = self.resolved_model.lower()
        return "pro" in m or "opus" in m

    @property
    def effective_max_bytes(self) -> int:
        """Auto-scale context window for high-capacity models."""
        if self.max_input_bytes != 60000:
            return self.max_input_bytes  # explicit override wins
        return 200_000 if self.is_pro_model else 60_000

    @property
    def ide_list(self) -> list[str]:
        return [t.strip() for t in self.ide_targets.split(",") if t.strip()]

    @property
    def agent_dir(self) -> Path:
        return self.root / ".agent"

    @property
    def bin_dir(self) -> Path:
        return self.agent_dir / "bin"

    @property
    def context_dir(self) -> Path:
        return self.agent_dir / "context"

    @property
    def compressed_dir(self) -> Path:
        return self.agent_dir / "compressed"

    @property
    def tasks_dir(self) -> Path:
        return self.agent_dir / "tasks"

    @property
    def rules_dir(self) -> Path:
        return self.agent_dir / "rules"

    @property
    def runs_dir(self) -> Path:
        return self.agent_dir / "runs"

    @property
    def logs_dir(self) -> Path:
        return self.agent_dir / "logs"


IGNORE_DIRS: Final[set[str]] = {
    ".git", ".next", ".svn", ".hg",
    "__pycache__", "node_modules",
    "dist", "build", "out", "coverage",
    "vendor", "tmp", "cache",
    ".venv", "venv", "env",
    ".mypy_cache", ".pytest_cache", ".ruff_cache",
    # generated / scaffold / planning — not production code
    ".agent", ".agent-bkp",
    "ctxcraft",
    "workspace",
    "legacy",
    "ai-workflow",
}

# Filename substrings that indicate planning/prompt docs, not source code.
# Used by _iter_repo_files to skip non-architectural noise files.
IGNORE_FILE_SUBSTRINGS: Final[tuple[str, ...]] = (
    "PROMPT_", "_PROMPT.", "NEXT_CHAT", "NUEVO_CHAT",
    "TEST_REPORT", "AGENTIC_SETUP",
)

BACKEND_HINTS: Final[tuple[str, ...]] = (
    "backend", "server", "api", "service", "controller", "controllers",
    "repo", "repository", "db", "database", "model", "models", "routes",
    "graphql", "grpc", "worker", "job", "queue", "handler", "middleware",
)

FRONTEND_HINTS: Final[tuple[str, ...]] = (
    "frontend", "web", "ui", "client", "pages", "page", "components",
    "component", "views", "view", "styles", "assets", "hooks",
    "store", "context", "layout", "widget",
)

DEVOPS_HINTS: Final[tuple[str, ...]] = (
    "docker", "compose", ".github", "github", "k8s", "kubernetes",
    "helm", "terraform", "infra", "deploy", "deployment", "ci", "cd",
    "nginx", "traefik", "helmfile", "cloudrun", "makefile", "justfile",
)
