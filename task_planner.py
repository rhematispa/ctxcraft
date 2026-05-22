from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from config import Settings
from llm_provider import Provider

_TASK_SYSTEM = (
    "You convert a compressed technical project context into a prioritized engineering task queue. "
    "You are concise, practical, and enterprise-focused. "
    "Think in terms of impact, risk, and dependencies."
)

_TASK_PROMPT = """\
Generate .agent/tasks/TASK_QUEUE.md from the master context below.

Organize tasks by priority tier:

## P0 — Critical (security, data integrity, outages)
## P1 — High (performance, scalability, major tech debt)
## P2 — Medium (refactoring, observability, DX)
## P3 — Low (nice-to-have, minor improvements)

For each task include:
- **Title:** short, action-oriented
- **Impact:** why it matters
- **Complexity:** Low / Medium / High
- **Dependencies:** other tasks that must complete first (or None)
- **Effort:** rough estimate (hours/days)

Rules:
- Order within each tier by dependency chain.
- Do not invent problems not supported by the context.
- Keep each task under 5 bullet points.
- Maximum 25 tasks total.

MASTER_CONTEXT:
{master_context}
"""


@dataclass
class TaskPlanner:
    settings: Settings
    provider: Provider

    def build_task_queue(self, master_context_path: Path) -> str:
        master_context = master_context_path.read_text(encoding="utf-8")
        prompt = _TASK_PROMPT.format(master_context=master_context)
        return self.provider.generate(system=_TASK_SYSTEM, prompt=prompt)
