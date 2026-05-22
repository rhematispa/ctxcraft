"""
L2 — Confidence Validator
Reads MASTER_CONTEXT.md, extracts verifiable claims via LLM, cross-checks
each claim against actual repo files with deterministic grep, and outputs
CONFIDENCE_REPORT.md with per-section scores and an overall confidence %.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from config import IGNORE_DIRS, Settings
from llm_provider import Provider

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# LLM prompts
# ---------------------------------------------------------------------------

_EXTRACT_SYSTEM = (
    "You extract verifiable factual claims from a technical context document. "
    "Each claim must be checkable by grepping or reading files in the repository. "
    "Output only a JSON array. No markdown. No prose. No code fences."
)

_EXTRACT_PROMPT = """\
Read this MASTER_CONTEXT document and extract every verifiable factual claim.

A verifiable claim is a concrete fact confirmable by searching the codebase:
- Technology versions or package names  (e.g. "React 19", "@nestjs/throttler")
- File or path references               (e.g. "src/main.ts", "Dockerfile")
- Config values                         (e.g. "min-instances=0", "allow read, write: if true")
- Role or enum names                    (e.g. "ADMIN", "PORTERO", "MANAGER")
- Module class names                    (e.g. "CompaniesModule", "GateAccessModule")
- Field / variable names                (e.g. "companyId", "Authorization: Bearer")
- Library identifiers                   (e.g. "nestjs-pino", "onSnapshot")
- Architectural constructs in code      (e.g. "subcollections", "companyId where clause")

Output a JSON array. Each element must have exactly these keys:
  "section"      — the MASTER_CONTEXT section this came from  (string)
  "claim"        — human-readable description of the claim     (string)
  "search_terms" — 1-3 exact tokens to grep for               (array of strings)
  "expected_in"  — file/dir path fragments where to search     (array of strings, [] = anywhere)

Only include claims verifiable by file content. Skip vague architectural opinions.

MASTER_CONTEXT:
{master_context}
"""

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class ClaimResult:
    section: str
    claim: str
    search_terms: list[str]
    expected_in: list[str]
    found: bool = False
    evidence: str = ""


@dataclass
class SectionScore:
    name: str
    total: int = 0
    verified: int = 0
    claims: list[ClaimResult] = field(default_factory=list)

    @property
    def score(self) -> float:
        return self.verified / self.total if self.total else 0.0

    @property
    def label(self) -> str:
        if self.score >= 0.85:
            return "HIGH"
        if self.score >= 0.60:
            return "MEDIUM"
        return "LOW"


# ---------------------------------------------------------------------------
# File search (deterministic — no LLM)
# ---------------------------------------------------------------------------

_TEXT_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", ".sh", ".bash",
    ".go", ".rs", ".java", ".kt", ".cs", ".rb", ".php", ".swift",
    ".sql", ".graphql", ".env", ".dockerfile", ".gradle", ".properties",
    ".html", ".htm", ".css", ".scss",
})


def _is_searchable(path: Path) -> bool:
    name = path.name.lower()
    if name in {"dockerfile", "makefile", "readme", "license", "justfile"}:
        return True
    return path.suffix.lower() in _TEXT_EXTENSIONS


def _search_repo(root: Path, terms: list[str], expected_in: list[str]) -> tuple[bool, str]:
    """
    Grep for any of `terms` in the repository.
    If `expected_in` is non-empty, restrict search to paths containing those fragments.
    Returns (found, evidence_line).
    """
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in IGNORE_DIRS for part in path.parts):
            continue
        if not _is_searchable(path):
            continue

        rel = str(path.relative_to(root))
        if expected_in and not any(hint in rel for hint in expected_in):
            continue

        try:
            raw = path.read_bytes()
            if b"\x00" in raw:
                continue
            text = raw.decode("utf-8", errors="ignore")
        except OSError:
            continue

        for term in terms:
            if term.lower() in text.lower():
                for line in text.splitlines():
                    if term.lower() in line.lower():
                        snippet = line.strip()[:120]
                        return True, f"`{rel}`: {snippet}"

    return False, ""


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------


@dataclass
class ConfidenceValidator:
    settings: Settings
    provider: Provider

    def validate(self, master_context_path: Path) -> str:
        """Run full validation and return the CONFIDENCE_REPORT.md content."""
        if not master_context_path.is_file():
            return "# CONFIDENCE REPORT\n\nERROR: MASTER_CONTEXT.md not found.\n"

        master_context = master_context_path.read_text(encoding="utf-8")

        log.info("L2 Validator — extracting claims from MASTER_CONTEXT...")
        claim_results = self._extract_claims(master_context)
        log.info("L2 Validator — extracted %d claims", len(claim_results))

        log.info("L2 Validator — verifying claims against repository files...")
        claim_results = self._verify_all(claim_results)

        sections = self._aggregate(claim_results)
        total_verified = sum(s.verified for s in sections.values())
        total_claims = sum(s.total for s in sections.values())
        overall = total_verified / total_claims if total_claims else 0.0

        log.info(
            "L2 Validator — overall confidence: %d%% (%d/%d)",
            int(overall * 100), total_verified, total_claims,
        )
        return self._render(sections, overall, total_verified, total_claims)

    # ------------------------------------------------------------------

    def _extract_claims(self, master_context: str) -> list[ClaimResult]:
        prompt = _EXTRACT_PROMPT.format(master_context=master_context)
        raw = self.provider.generate(system=_EXTRACT_SYSTEM, prompt=prompt).strip()

        # Strip markdown fences that some models add despite instructions
        if raw.startswith("```"):
            raw = re.sub(r"^```[a-z]*\n?", "", raw, flags=re.IGNORECASE)
            raw = re.sub(r"\n?```$", "", raw)
            raw = raw.strip()

        try:
            data: list = json.loads(raw)
        except json.JSONDecodeError:
            match = re.search(r"\[.*?\]", raw, re.DOTALL)
            if match:
                try:
                    data = json.loads(match.group())
                except json.JSONDecodeError:
                    log.warning("L2 Validator — could not parse JSON claims; skipping.")
                    return []
            else:
                log.warning("L2 Validator — no JSON array found in LLM response.")
                return []

        results: list[ClaimResult] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            terms = item.get("search_terms", [])
            if not terms:
                continue
            results.append(ClaimResult(
                section=str(item.get("section", "Unknown")),
                claim=str(item.get("claim", "")),
                search_terms=[str(t) for t in terms],
                expected_in=[str(e) for e in item.get("expected_in", [])],
            ))
        return results

    def _verify_all(self, claims: list[ClaimResult]) -> list[ClaimResult]:
        root = self.settings.root
        for c in claims:
            if not c.search_terms:
                c.found = False
                continue
            c.found, c.evidence = _search_repo(root, c.search_terms, c.expected_in)
        return claims

    @staticmethod
    def _aggregate(claims: list[ClaimResult]) -> dict[str, SectionScore]:
        sections: dict[str, SectionScore] = {}
        for c in claims:
            if c.section not in sections:
                sections[c.section] = SectionScore(name=c.section)
            sec = sections[c.section]
            sec.total += 1
            sec.claims.append(c)
            if c.found:
                sec.verified += 1
        return sections

    @staticmethod
    def _render(
        sections: dict[str, SectionScore],
        overall: float,
        total_verified: int,
        total_claims: int,
    ) -> str:
        overall_pct = int(overall * 100)
        overall_label = "HIGH" if overall >= 0.85 else ("MEDIUM" if overall >= 0.60 else "LOW")

        lines: list[str] = [
            "# CONFIDENCE REPORT",
            "",
            "> Generated by ctxcraft L2 Validator — deterministic claim verification.",
            "",
            f"## Overall Confidence: {overall_pct}% [{overall_label}]",
            "",
            f"- Verified: **{total_verified}** / **{total_claims}** claims",
            "",
            "## Section Scores",
            "",
            "| Section | Score | Verified / Total | Level |",
            "|---------|------:|:----------------:|-------|",
        ]

        for name, sec in sorted(sections.items()):
            pct = int(sec.score * 100)
            lines.append(f"| {name} | {pct}% | {sec.verified} / {sec.total} | {sec.label} |")

        lines.append("")
        lines.append("## Claim Details")
        lines.append("")

        for name, sec in sorted(sections.items()):
            pct = int(sec.score * 100)
            lines.append(f"### {name} — {pct}% ({sec.label})")
            lines.append("")
            for c in sec.claims:
                icon = "✓" if c.found else "✗"
                lines.append(f"- {icon} **{c.claim}**")
                if c.found and c.evidence:
                    lines.append(f"  - Evidence: {c.evidence}")
                else:
                    lines.append(f"  - Search: `{', '.join(c.search_terms)}`")
            lines.append("")

        return "\n".join(lines)
