from __future__ import annotations

import concurrent.futures as cf
import logging
from dataclasses import dataclass
from pathlib import Path

from config import Settings
from llm_provider import Provider

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# System prompts
# ---------------------------------------------------------------------------

_CLAUDE_SYSTEM = (
    "You generate CLAUDE.md files for Claude Code (Anthropic's AI CLI). "
    "This file is loaded at startup and gives the AI instant, accurate project context. "
    "Output crisp structured markdown. Be concrete. No filler."
)

_RULES_SYSTEM = (
    "You generate AI coding assistant rule files (.cursorrules / .clinerules / .windsurfrules). "
    "These files guide AI-assisted code completions and generation inside IDEs. "
    "Output directive markdown. Be concise. Use 'Always X' and 'Never Y' phrasing."
)

_GEMINI_SYSTEM = (
    "You generate GEMINI.md files for Gemini Code Assist (Google's AI coding tool). "
    "This file is loaded as project context. Output crisp structured markdown. "
    "Be concrete. No filler. Optimized for Google's coding assistant."
)

_COPILOT_SYSTEM = (
    "You generate .github/copilot-instructions.md for GitHub Copilot. "
    "This file defines coding standards and architecture context for AI suggestions. "
    "Output structured, code-focused markdown."
)

# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------

_CLAUDE_PROMPT = """\
Generate CLAUDE.md for this project. Claude Code reads this file at every session start.

Use exactly these sections:

# <Project Name>

## Architecture
2-3 sentences. How the system is structured, main boundaries.

## Tech Stack
- Language / Runtime
- Framework(s)
- Database / Storage
- Infrastructure / Cloud
- Key libraries

## Build & Run
```bash
# install
# run dev
# run prod
```

## Test
```bash
# run tests
# run specific suite
```

## Code Conventions
- Key architectural patterns enforced
- Naming conventions
- Module structure rules
- Error handling approach

## Known Risks
- Critical security issues
- Technical debt items
- Performance risks

Constraints: under 700 words. No placeholder text. If a command is UNKNOWN, omit that section.

MASTER_CONTEXT:
{master_context}
"""

_RULES_PROMPT = """\
Generate an AI coding rules file for .cursorrules / .clinerules / .windsurfrules.
This file is read by AI coding assistants (Cursor, Cline, Windsurf) before every suggestion.

Use exactly this structure:

# <Project Name> — AI Coding Rules

## Stack
- (bullet list of tech stack)

## Always do
- Directive rules the AI must follow when writing code for this project

## Never do
- Anti-patterns, wrong abstractions, mistakes to avoid in this codebase

## Architecture rules
- Module boundaries to respect
- Layer rules (what can import what)
- Domain conventions

## Security constraints
- Non-negotiable security rules specific to this project

Constraints: under 500 words. Directive only. No explanations, no prose.

MASTER_CONTEXT:
{master_context}
"""

_GEMINI_PROMPT = """\
Generate GEMINI.md for this project. Gemini Code Assist reads this as project context.

Use exactly these sections:

# <Project Name>

## Project Summary
2-3 sentences. What this system does and its main boundaries.

## Tech Stack
- Language / Runtime
- Framework(s)
- Database / Storage
- Infrastructure / Cloud
- Key integrations

## Build & Run
```bash
# install dependencies
# run dev server
# run production
```

## Test
```bash
# run tests
```

## Architecture Notes
- Main module structure
- Key design patterns
- Data flow summary

## Coding Conventions
- Naming rules
- Layer rules (what can import what)
- Error handling approach

## Do not
- Anti-patterns specific to this codebase
- Libraries or approaches to avoid

Constraints: under 700 words. Concrete. No placeholder text.

MASTER_CONTEXT:
{master_context}
"""

_COPILOT_PROMPT = """\
Generate .github/copilot-instructions.md for GitHub Copilot.

Use exactly this structure:

## About this project
One paragraph: what it does, main tech stack.

## Coding standards
Bullet list of code style and structure rules.

## Patterns to follow
Bullet list of architectural patterns used in this codebase.

## Testing approach
How tests are organized. What to test.

## Do not suggest
Bullet list of patterns, libraries, or approaches to avoid.

Constraints: under 500 words. Practical and code-focused.

MASTER_CONTEXT:
{master_context}
"""

# ---------------------------------------------------------------------------
# Target registry
# Each entry: (primary_output_path, system, prompt_template, [aliases])
# Entries sharing the same prompt_template share one LLM call.
# ---------------------------------------------------------------------------

_TARGETS: list[tuple[str, str, str, list[str]]] = [
    (
        "CLAUDE.md",
        _CLAUDE_SYSTEM,
        _CLAUDE_PROMPT,
        [],
    ),
    (
        "GEMINI.md",
        _GEMINI_SYSTEM,
        _GEMINI_PROMPT,
        [],
    ),
    (
        ".cursorrules",
        _RULES_SYSTEM,
        _RULES_PROMPT,
        # same content → different paths (MDC gets a frontmatter wrapper)
        [".clinerules", ".windsurfrules", ".cursor/rules/project.mdc"],
    ),
    (
        ".github/copilot-instructions.md",
        _COPILOT_SYSTEM,
        _COPILOT_PROMPT,
        [],
    ),
]

# Map each IDE name to its output path for filtering via --ide flag
_IDE_NAME_TO_PATH: dict[str, str] = {
    "claude":    "CLAUDE.md",
    "gemini":    "GEMINI.md",
    "cursor":    ".cursorrules",
    "cline":     ".clinerules",
    "windsurf":  ".windsurfrules",
    "copilot":   ".github/copilot-instructions.md",
}


@dataclass
class IdeGenerator:
    settings: Settings
    provider: Provider

    def generate(self, master_context_path: Path) -> dict[str, str]:
        """
        Generate IDE config files from MASTER_CONTEXT.md.
        Returns {output_path: "OK" | "FAIL: <reason>"}.
        """
        if not master_context_path.is_file():
            log.error("MASTER_CONTEXT.md not found: %s", master_context_path)
            return {"MASTER_CONTEXT.md": "FAIL: file not found"}

        master_context = master_context_path.read_text(encoding="utf-8")
        active_ides = set(self.settings.ide_list)

        def _target_is_active(primary: str, aliases: list[str]) -> bool:
            paths = {primary, *aliases}
            return any(
                _IDE_NAME_TO_PATH.get(ide) in paths
                for ide in active_ides
            )

        def _run(primary: str, system: str, tmpl: str, aliases: list[str]) -> dict[str, str]:
            if not _target_is_active(primary, aliases):
                return {}
            results: dict[str, str] = {}
            try:
                prompt = tmpl.format(master_context=master_context)
                content = self.provider.generate(system=system, prompt=prompt)
                cleaned = content.strip() + "\n"

                for rel_path in [primary, *aliases]:
                    # Skip alias paths for IDEs not in active list
                    ide_name = next(
                        (k for k, v in _IDE_NAME_TO_PATH.items() if v == rel_path), None
                    )
                    if ide_name and ide_name not in active_ides:
                        continue
                    out = self.settings.root / rel_path
                    out.parent.mkdir(parents=True, exist_ok=True)

                    # Cursor new format (.mdc) requires YAML frontmatter
                    if rel_path.endswith(".mdc"):
                        file_content = (
                            "---\n"
                            "description: Project coding rules and architecture context\n"
                            "globs:\n"
                            "alwaysApply: true\n"
                            "---\n\n"
                        ) + cleaned
                    else:
                        file_content = cleaned

                    out.write_text(file_content, encoding="utf-8")
                    results[rel_path] = "OK"
                    log.info("  ✓ %s", rel_path)

            except Exception as exc:
                results[primary] = f"FAIL: {exc}"
                log.error("  ✗ %s — %s", primary, exc)

            return results

        all_results: dict[str, str] = {}

        with cf.ThreadPoolExecutor(max_workers=4) as executor:
            futures = [
                executor.submit(_run, primary, system, tmpl, aliases)
                for primary, system, tmpl, aliases in _TARGETS
            ]
            for future in cf.as_completed(futures):
                all_results.update(future.result())

        return all_results
