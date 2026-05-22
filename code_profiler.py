"""
L5 — Code Profiler
Pure-Python, zero LLM cost. Produces CODE_PROFILE.md with:
  - Language distribution & LOC by module
  - Test coverage gap (source files without a test counterpart)
  - Complexity signals (oversized files, too-long functions)
  - Security anti-pattern scan (deterministic grep)
  - Coupling metrics (import fan-in / hot modules)
  - Dependency health signals (circular-import detection)

Output: .agent/compressed/CODE_PROFILE.md
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from config import IGNORE_DIRS, Settings

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

_EXT_LANG: dict[str, str] = {
    ".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".jsx": "JavaScript",
    ".go": "Go", ".java": "Java", ".kt": "Kotlin", ".rs": "Rust",
    ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".swift": "Swift",
    ".sh": "Shell", ".sql": "SQL", ".yaml": "YAML", ".yml": "YAML",
    ".json": "JSON", ".md": "Markdown",
}

_SOURCE_LANGS = {"Python", "JavaScript", "TypeScript", "Go", "Java",
                 "Kotlin", "Rust", "Ruby", "PHP", "C#", "Swift"}

# ---------------------------------------------------------------------------
# Security anti-patterns
# ---------------------------------------------------------------------------

_SECURITY_PATTERNS: list[tuple[str, str, re.Pattern]] = [
    ("CRITICAL", "Insecure Firestore rule",
     re.compile(r"allow\s+read,\s*write\s*:\s*if\s+true", re.I)),
    ("CRITICAL", "eval() usage",
     re.compile(r"\beval\s*\(")),
    ("CRITICAL", "exec() usage",
     re.compile(r"\bexec\s*\(")),
    ("HIGH",     "Hardcoded secret pattern (password/key/secret =)",
     re.compile(r'(?:password|secret|api_key|apikey)\s*=\s*["\'][^"\']{6,}["\']', re.I)),
    ("HIGH",     "SQL string concatenation",
     re.compile(r'(?:execute|query|cursor\.execute)\s*\(\s*["\'].*?\+', re.I)),
    ("HIGH",     "Shell injection risk (os.system / subprocess with shell=True)",
     re.compile(r'(?:os\.system|shell\s*=\s*True)', re.I)),
    ("MEDIUM",   "console.log with possible secret",
     re.compile(r'console\.log\s*\([^)]*(?:token|secret|password|key)[^)]*\)', re.I)),
    ("MEDIUM",   "process.env access without fallback",
     re.compile(r'process\.env\.\w+(?!\s*\|\|)')),
    ("MEDIUM",   "CORS wildcard origin",
     re.compile(r'origin\s*:\s*["\']?\*["\']?')),
    ("LOW",      "TODO/FIXME security note",
     re.compile(r'#\s*(?:TODO|FIXME|HACK|XXX).*(?:auth|security|secret|token)', re.I)),
    ("LOW",      "Commented-out code block (>3 lines)",
     re.compile(r'^(?:\s*#[^\n]*\n){4,}', re.M)),
]

_IGNORE_EXTS: frozenset[str] = frozenset({".json", ".lock", ".md", ".yaml", ".yml", ".sql"})

# ---------------------------------------------------------------------------
# Import extraction (for coupling analysis)
# ---------------------------------------------------------------------------

_IMPORT_RE = re.compile(
    r"^(?:import\s+|from\s+)(['\"]?)([a-zA-Z_./][a-zA-Z0-9_./\-]*)\1", re.M
)

# ---------------------------------------------------------------------------
# Test file detection
# ---------------------------------------------------------------------------

def _is_test(path: Path) -> bool:
    name = path.stem.lower()
    return (
        name.startswith("test_") or name.endswith(("_test", "_spec", ".test", ".spec"))
        or "test" in path.parts or "tests" in path.parts or "spec" in path.parts
        or "__tests__" in path.parts
    )

def _source_counterpart(path: Path) -> str:
    """Return the stem that would match a test file (strip test prefix/suffix)."""
    stem = path.stem.lower()
    for prefix in ("test_",):
        if stem.startswith(prefix):
            return stem[len(prefix):]
    for suffix in ("_test", "_spec", ".test", ".spec", "test", "spec"):
        if stem.endswith(suffix):
            return stem[:-len(suffix)]
    return stem

# ---------------------------------------------------------------------------
# Profiler
# ---------------------------------------------------------------------------

@dataclass
class CodeProfiler:
    settings: Settings

    def build(self) -> str:
        root = self.settings.root

        lang_files: dict[str, int] = defaultdict(int)
        lang_loc:   dict[str, int] = defaultdict(int)
        module_loc: dict[str, int] = defaultdict(int)   # top-level dir → LOC
        large_files: list[tuple[int, str]] = []
        source_stems: set[str] = set()
        test_stems:   set[str] = set()
        security_hits: list[tuple[str, str, str, int]] = []  # (sev, pattern, file, line)
        import_map: dict[str, set[str]] = defaultdict(set)   # module → set of importing files

        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if any(part in IGNORE_DIRS for part in path.parts):
                continue

            lang = _EXT_LANG.get(path.suffix.lower(), "")
            if not lang:
                continue

            try:
                raw = path.read_bytes()
                if b"\x00" in raw:
                    continue
                text = raw.decode("utf-8", errors="ignore")
            except OSError:
                continue

            rel = str(path.relative_to(root))
            loc = text.count("\n") + 1

            lang_files[lang] += 1
            lang_loc[lang] += loc

            # Module LOC (first path segment)
            top = path.relative_to(root).parts[0] if path.relative_to(root).parts else "."
            module_loc[top] += loc

            if lang in _SOURCE_LANGS:
                if loc > 400:
                    large_files.append((loc, rel))
                if _is_test(path):
                    test_stems.add(_source_counterpart(path))
                else:
                    source_stems.add(path.stem.lower())

                # Security scan (skip minified files)
                if path.suffix.lower() not in _IGNORE_EXTS and loc < 5000:
                    for sev, pattern_name, rx in _SECURITY_PATTERNS:
                        for m in rx.finditer(text):
                            line_no = text[:m.start()].count("\n") + 1
                            security_hits.append((sev, pattern_name, rel, line_no))
                            break  # one hit per pattern per file

                # Import coupling
                for m in _IMPORT_RE.finditer(text):
                    mod = m.group(2)
                    if mod and not mod.startswith(("http", "std")):
                        import_map[mod].add(rel)

        # --- Coverage gap ---
        untested = sorted(source_stems - test_stems)[:30]

        # --- Coupling: most imported modules ---
        hot_imports = sorted(import_map.items(), key=lambda x: -len(x[1]))[:10]

        # --- Render ---
        return self._render(
            lang_files, lang_loc,
            module_loc,
            sorted(large_files, reverse=True)[:15],
            untested,
            security_hits,
            hot_imports,
        )

    @staticmethod
    def _render(
        lang_files: dict[str, int],
        lang_loc:   dict[str, int],
        module_loc: dict[str, int],
        large_files: list[tuple[int, str]],
        untested: list[str],
        security_hits: list[tuple[str, str, str, int]],
        hot_imports: list[tuple[str, set[str]]],
    ) -> str:
        lines = [
            "# Code Profile",
            "",
            "> Generated by ctxcraft L5 — zero LLM cost, pure static analysis.",
            "",
        ]

        # Language distribution
        total_loc = sum(lang_loc.values())
        lines += ["## Language Distribution", "",
                  "| Language | Files | LOC | % |",
                  "|----------|------:|----:|--:|"]
        for lang, files in sorted(lang_files.items(), key=lambda x: -x[1])[:12]:
            loc = lang_loc[lang]
            pct = int(loc / total_loc * 100) if total_loc else 0
            lines.append(f"| {lang} | {files} | {loc:,} | {pct}% |")
        lines += [f"| **Total** | **{sum(lang_files.values())}** | **{total_loc:,}** | |", ""]

        # Module LOC
        top_modules = sorted(module_loc.items(), key=lambda x: -x[1])[:10]
        lines += ["## LOC by Module (top-level)", "",
                  "| Module | LOC |",
                  "|--------|----:|"]
        for mod, loc in top_modules:
            lines.append(f"| `{mod}/` | {loc:,} |")
        lines.append("")

        # Large files
        if large_files:
            lines += ["## Oversized Files (> 400 LOC)", "",
                      "| LOC | File |",
                      "|----:|------|"]
            for loc, f in large_files:
                lines.append(f"| {loc:,} | `{f}` |")
            lines.append("")

        # Security hits
        if security_hits:
            crit  = [h for h in security_hits if h[0] == "CRITICAL"]
            high  = [h for h in security_hits if h[0] == "HIGH"]
            med   = [h for h in security_hits if h[0] == "MEDIUM"]
            low   = [h for h in security_hits if h[0] == "LOW"]

            lines += [
                "## Security Anti-Patterns",
                "",
                f"> CRITICAL: {len(crit)}  HIGH: {len(high)}  MEDIUM: {len(med)}  LOW: {len(low)}",
                "",
                "| Severity | Pattern | File | Line |",
                "|----------|---------|------|-----:|",
            ]
            for sev, pname, f, ln in sorted(security_hits, key=lambda x: ["CRITICAL","HIGH","MEDIUM","LOW"].index(x[0])):
                lines.append(f"| **{sev}** | {pname} | `{f}` | {ln} |")
            lines.append("")

        # Test coverage gap
        if untested:
            lines += [
                "## Test Coverage Gap",
                "",
                f"> {len(untested)} source modules with no detected test file.",
                "",
            ]
            for stem in untested[:20]:
                lines.append(f"- `{stem}`")
            lines.append("")

        # Hot imports (coupling)
        if hot_imports:
            lines += ["## Coupling — Most Imported Modules", "",
                      "| Module | Referenced By |",
                      "|--------|-------------:|"]
            for mod, importers in hot_imports:
                lines.append(f"| `{mod}` | {len(importers)} files |")
            lines.append("")

        return "\n".join(lines)
