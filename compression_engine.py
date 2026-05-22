from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from config import Settings
from llm_provider import Provider

_COMPRESSION_SYSTEM = (
    "You compress technical markdown into a single reusable master context. "
    "Keep durable facts: architecture, tech stack, dependencies, risks, decisions. "
    "Remove duplication. Be compact."
)

_COMPRESSION_PROMPT = """\
Compress the following documents into .agent/compressed/MASTER_CONTEXT.md.

Rules:
- Eliminate all duplicated information.
- Preserve: architecture, tech stack, module structure, critical risks, key decisions.
- Prefer bullets over prose.
- Use UNKNOWN when data is missing.
- Output only the compressed document. No preamble.
- ONLY include claims verifiable from source code files (.ts, .js, .py, .json, Dockerfile, etc.).
- DO NOT use planning documents, AI prompt files, or chat transcripts as evidence for any claim.
- Target 50-80 high-confidence, code-grounded claims. Fewer precise claims > many uncertain ones.

DOCUMENTS:

{documents}
"""


@dataclass
class CompressionEngine:
    settings: Settings
    provider: Provider

    def build_master_context(self, context_files: list[Path]) -> str:
        parts: list[str] = []
        for path in context_files:
            if path.is_file() and path.suffix.lower() == ".md":
                parts.append(f"## FILE: {path.name}\n\n{path.read_text(encoding='utf-8')}")
        documents = "\n\n---\n\n".join(parts)
        prompt = _COMPRESSION_PROMPT.format(documents=documents)
        return self.provider.generate(system=_COMPRESSION_SYSTEM, prompt=prompt)
