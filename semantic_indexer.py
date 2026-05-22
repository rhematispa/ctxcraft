"""
L4 — Semantic Indexer
Deterministic symbol extraction (Python ast + regex for 8 languages) +
one lightweight LLM call to produce domain concept mappings.

Outputs:
  .agent/compressed/SEMANTIC_INDEX.json  — machine-readable full index
  .agent/compressed/SEMANTIC_INDEX.md   — compact IDE context (< 300 lines)
"""
from __future__ import annotations

import ast as pyast
import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from config import IGNORE_DIRS, Settings
from llm_provider import Provider

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

_EXT_LANG: dict[str, str] = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".jsx": "javascript",
    ".go": "go", ".java": "java", ".kt": "kotlin", ".kts": "kotlin",
    ".rs": "rust", ".rb": "ruby", ".php": "php", ".cs": "csharp", ".swift": "swift",
}

def _lang(path: Path) -> str | None:
    return _EXT_LANG.get(path.suffix.lower())

# ---------------------------------------------------------------------------
# Symbol containers
# ---------------------------------------------------------------------------

class FileSymbols(NamedTuple):
    classes: list[str]
    functions: list[str]
    interfaces: list[str]
    exports: list[str]
    endpoints: list[tuple[str, str]]   # (METHOD, /path)
    imports: list[str]

_EMPTY = FileSymbols([], [], [], [], [], [])

# ---------------------------------------------------------------------------
# Regex patterns
# ---------------------------------------------------------------------------

_JS_CLASS   = re.compile(r'^\s*(?:export\s+)?(?:abstract\s+)?class\s+(\w+)', re.M)
_JS_FN      = re.compile(r'^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)', re.M)
_JS_CFN     = re.compile(r'^\s*export\s+const\s+(\w+)\s*=\s*(?:async\s*)?\(', re.M)
_JS_IFACE   = re.compile(r'^\s*(?:export\s+)?interface\s+(\w+)', re.M)
_JS_TYPE    = re.compile(r'^\s*(?:export\s+)?type\s+(\w+)\s*=', re.M)
_JS_IMPORT  = re.compile(r"^import\s+.+?\s+from\s+['\"](.+?)['\"]", re.M)
_NEST_EP    = re.compile(r'@(Get|Post|Put|Patch|Delete)\([\'"]?(/[^\'")]*)?[\'"]?\)', re.M)
_EXPRESS_EP = re.compile(r'(?:router|app)\.(get|post|put|patch|delete)\([\'"]([^\'",\s]+)[\'"]', re.M)

_GO_FN      = re.compile(r'^func\s+(?:\(\w+\s+\*?\w+\)\s+)?(\w+)\s*\(', re.M)
_GO_TYPE    = re.compile(r'^type\s+(\w+)\s+(?:struct|interface)', re.M)

_JAVA_CLS   = re.compile(r'\b(?:class|interface|enum)\s+(\w+)', re.M)
_JAVA_MTH   = re.compile(r'(?:public|private|protected)\s+\S+\s+(\w+)\s*\([^)]*\)\s*(?:throws\s+\S+\s*)?\{', re.M)
_SPRING_EP  = re.compile(r'@(?:Get|Post|Put|Patch|Delete)Mapping\([\'"]?(/[^\'")]*)?[\'"]?\)', re.M)

_RUST_FN    = re.compile(r'^(?:pub\s+)?fn\s+(\w+)', re.M)
_RUST_ST    = re.compile(r'^(?:pub\s+)?struct\s+(\w+)', re.M)
_RUST_EN    = re.compile(r'^(?:pub\s+)?enum\s+(\w+)', re.M)
_RUST_TR    = re.compile(r'^(?:pub\s+)?trait\s+(\w+)', re.M)

# ---------------------------------------------------------------------------
# Extractors per language
# ---------------------------------------------------------------------------

def _py(text: str) -> FileSymbols:
    try:
        tree = pyast.parse(text)
    except SyntaxError:
        return _EMPTY
    classes   = [n.name for n in pyast.walk(tree) if isinstance(n, pyast.ClassDef)]
    functions = [n.name for n in pyast.walk(tree)
                 if isinstance(n, (pyast.FunctionDef, pyast.AsyncFunctionDef))
                 and not n.name.startswith("_")]
    imports: list[str] = []
    for n in pyast.walk(tree):
        if isinstance(n, pyast.Import):
            imports.extend(a.name for a in n.names)
        elif isinstance(n, pyast.ImportFrom) and n.module:
            imports.append(n.module)
    return FileSymbols(classes, functions, [], [], [], imports)


def _jsts(text: str) -> FileSymbols:
    endpoints = (
        [(m.upper(), (p or "/")) for m, p in _NEST_EP.findall(text)] +
        [(m.upper(), p) for m, p in _EXPRESS_EP.findall(text)]
    )
    return FileSymbols(
        classes    = _JS_CLASS.findall(text),
        functions  = _JS_FN.findall(text) + _JS_CFN.findall(text),
        interfaces = _JS_IFACE.findall(text),
        exports    = _JS_TYPE.findall(text),
        endpoints  = endpoints,
        imports    = _JS_IMPORT.findall(text),
    )


def _go(text: str) -> FileSymbols:
    return FileSymbols([], _GO_FN.findall(text), [], _GO_TYPE.findall(text), [], [])


def _java(text: str) -> FileSymbols:
    eps = [(m.upper(), (p or "/")) for m, p in
           re.findall(r'@(Get|Post|Put|Patch|Delete)Mapping\([\'"]?(/[^\'")]*)?[\'"]?\)', text)]
    methods = [m for m in _JAVA_MTH.findall(text) if not m.startswith("<")]
    return FileSymbols(_JAVA_CLS.findall(text), methods[:30], [], [], eps, [])


def _rust(text: str) -> FileSymbols:
    return FileSymbols(
        _RUST_ST.findall(text) + _RUST_EN.findall(text),
        _RUST_FN.findall(text),
        _RUST_TR.findall(text),
        [], [], [],
    )


def _extract(path: Path, text: str, lang: str) -> FileSymbols:
    try:
        if lang == "python":              return _py(text)
        if lang in ("javascript", "typescript"): return _jsts(text)
        if lang == "go":                  return _go(text)
        if lang in ("java", "kotlin"):    return _java(text)
        if lang == "rust":                return _rust(text)
    except Exception as exc:
        log.debug("extract failed %s: %s", path.name, exc)
    return _EMPTY

# ---------------------------------------------------------------------------
# LLM — domain concept map
# ---------------------------------------------------------------------------

_CONCEPT_SYSTEM = (
    "You map code symbols to domain concepts. Output only JSON. No prose."
)

_CONCEPT_PROMPT = """\
Given the following file→symbol list from a software project, group the symbols
into high-level domain concepts (e.g. Authentication, Orders, Payments).

Output a JSON object:
{{
  "ConceptName": {{
    "files": ["path/fragment/"],
    "symbols": ["SymbolA", "SymbolB"]
  }}
}}

Max 12 concepts. Only meaningful domain groupings. No infrastructure concepts.

SYMBOL LIST:
{symbol_list}
"""

# ---------------------------------------------------------------------------
# Main indexer
# ---------------------------------------------------------------------------

@dataclass
class SemanticIndexer:
    settings: Settings
    provider: Provider

    def build(self) -> tuple[str, str]:
        """
        Returns (SEMANTIC_INDEX.md content, SEMANTIC_INDEX.json content).
        """
        root = self.settings.root
        index: dict[str, dict] = {}
        all_endpoints: list[dict] = []
        import_counts: dict[str, int] = defaultdict(int)

        log.info("L4 — scanning symbols...")
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if any(part in IGNORE_DIRS for part in path.parts):
                continue
            lang = _lang(path)
            if not lang:
                continue
            try:
                raw = path.read_bytes()
                if b"\x00" in raw:
                    continue
                text = raw.decode("utf-8", errors="ignore")
            except OSError:
                continue

            syms = _extract(path, text, lang)
            rel = str(path.relative_to(root))

            if not any([syms.classes, syms.functions, syms.interfaces,
                        syms.exports, syms.endpoints]):
                continue

            entry: dict = {"lang": lang}
            if syms.classes:     entry["classes"]    = syms.classes[:20]
            if syms.functions:   entry["functions"]  = syms.functions[:20]
            if syms.interfaces:  entry["interfaces"] = syms.interfaces[:15]
            if syms.exports:     entry["types"]      = syms.exports[:15]
            if syms.endpoints:
                entry["endpoints"] = [{"method": m, "path": p} for m, p in syms.endpoints]
                all_endpoints.extend(
                    {"method": m, "path": p, "file": rel}
                    for m, p in syms.endpoints
                )
            if syms.imports:
                entry["imports"] = syms.imports[:15]
                for imp in syms.imports:
                    # Count only relative imports (local modules)
                    if imp.startswith(".") or (not imp.startswith(("@", "std", "fmt"))):
                        import_counts[imp] += 1

            index[rel] = entry

        log.info("L4 — found %d files with symbols, %d endpoints", len(index), len(all_endpoints))

        # --- Build compact symbol list for LLM concept mapping ---
        symbol_list_lines: list[str] = []
        for rel, entry in sorted(index.items()):
            parts = []
            if entry.get("classes"):    parts.append("[cls] " + ", ".join(entry["classes"][:5]))
            if entry.get("functions"):  parts.append("[fn] "  + ", ".join(entry["functions"][:5]))
            if entry.get("interfaces"): parts.append("[ifc] " + ", ".join(entry["interfaces"][:3]))
            if entry.get("endpoints"):
                eps = ", ".join(f"{e['method']} {e['path']}" for e in entry["endpoints"][:3])
                parts.append(f"[ep] {eps}")
            if parts:
                symbol_list_lines.append(f"{rel}: " + " | ".join(parts))

        symbol_summary = "\n".join(symbol_list_lines[:150])  # cap to avoid huge prompt

        log.info("L4 — generating domain concept map (LLM)...")
        concept_map: dict = {}
        try:
            raw = self.provider.generate(
                system=_CONCEPT_SYSTEM,
                prompt=_CONCEPT_PROMPT.format(symbol_list=symbol_summary),
            ).strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```[a-z]*\n?", "", raw, flags=re.I)
                raw = re.sub(r"\n?```$", "", raw)
            concept_map = json.loads(raw)
        except Exception as exc:
            log.warning("L4 concept map failed: %s", exc)

        # --- Hot modules (most imported) ---
        hot = sorted(import_counts.items(), key=lambda x: -x[1])[:10]

        # --- Build JSON output ---
        full_index = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "stats": {
                "indexed_files": len(index),
                "total_endpoints": len(all_endpoints),
                "languages": dict(sorted(
                    defaultdict(int, {e["lang"]: 1 for e in index.values()}).items()
                )),
            },
            "domain_concepts": concept_map,
            "api_endpoints": all_endpoints[:100],
            "hot_modules": [{"module": m, "import_count": c} for m, c in hot],
            "files": index,
        }
        # Fix language counts
        lang_counts: dict[str, int] = defaultdict(int)
        for e in index.values():
            lang_counts[e["lang"]] += 1
        full_index["stats"]["languages"] = dict(sorted(lang_counts.items(), key=lambda x: -x[1]))

        json_out = json.dumps(full_index, indent=2, ensure_ascii=False)

        # --- Build MD output (compact, IDE-friendly) ---
        md_out = self._render_md(concept_map, all_endpoints, hot, index, len(index))

        return md_out, json_out

    @staticmethod
    def _render_md(
        concept_map: dict,
        endpoints: list[dict],
        hot: list[tuple],
        index: dict,
        total_files: int,
    ) -> str:
        lines = [
            "# Semantic Index",
            "",
            f"> Auto-generated by ctxcraft L4 — {total_files} files indexed.",
            "",
        ]

        if concept_map:
            lines += ["## Domain Concepts", ""]
            for concept, data in concept_map.items():
                syms = ", ".join(data.get("symbols", [])[:6])
                files = ", ".join(f"`{f}`" for f in data.get("files", [])[:3])
                lines.append(f"- **{concept}**: {syms}")
                if files:
                    lines.append(f"  - {files}")
            lines.append("")

        if endpoints:
            lines += ["## API Endpoints", "",
                      "| Method | Path | File |",
                      "|--------|------|------|"]
            for ep in endpoints[:40]:
                lines.append(f"| `{ep['method']}` | `{ep['path']}` | `{ep['file']}` |")
            lines.append("")

        if hot:
            lines += ["## Hot Modules (most referenced)", ""]
            for i, (mod, count) in enumerate(hot[:8], 1):
                lines.append(f"{i}. `{mod}` — referenced {count}×")
            lines.append("")

        # Core symbols table (top classes/interfaces only)
        core_symbols: list[tuple[str, str, str]] = []
        for rel, entry in sorted(index.items()):
            for cls in entry.get("classes", [])[:3]:
                core_symbols.append((cls, "class", rel))
            for ifc in entry.get("interfaces", [])[:2]:
                core_symbols.append((ifc, "interface", rel))

        if core_symbols:
            lines += [
                "## Core Symbols",
                "",
                "| Symbol | Type | File |",
                "|--------|------|------|",
            ]
            for sym, stype, rel in core_symbols[:60]:
                lines.append(f"| `{sym}` | {stype} | `{rel}` |")
            lines.append("")

        return "\n".join(lines)
