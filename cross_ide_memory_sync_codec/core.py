"""Core parsers, serializers, and LWW-element-set CRDT merger for cross-IDE memory sync."""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence, Tuple


class MemoryFormat(str, Enum):
    AGENTS_MD = "agents_md"
    CLAUDE_MD = "claude_md"
    CURSORRULES = "cursorrules"


def _stable_entry_id(title: str, content: str) -> str:
    norm = re.sub(r"\s+", " ", f"{title}:{content}".strip().lower())
    return "mem-" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:10]


def parse_timestamp(val: Any) -> float:
    """Parse numeric epoch or ISO-8601 timestamp into float seconds."""
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    text = str(val).strip()
    try:
        return float(text)
    except ValueError:
        pass
    iso = text.replace("Z", "+00:00")
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


@dataclass(frozen=True)
class MemoryEntry:
    entry_id: str
    title: str
    content: str
    scope_globs: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    updated_at: float = 0.0
    origin_ide: str = "agents_md"
    deleted: bool = False

    def lww_key(self) -> Tuple[float, int, str]:
        # Deterministic tie-break: timestamp, add beats delete at equal ts? or lexicographical IDE
        return (self.updated_at, 0 if self.deleted else 1, self.origin_ide)


@dataclass(frozen=True)
class MemoryConflict:
    entry_id: str
    kind: str
    ide_a: str
    ide_b: str
    ts_a: float
    ts_b: float
    message: str


@dataclass
class SyncReport:
    entries: List[MemoryEntry]
    tombstones: List[MemoryEntry]
    conflicts: List[MemoryConflict]
    rendered: Dict[MemoryFormat, str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "activeCount": len(self.entries),
            "tombstoneCount": len(self.tombstones),
            "conflictCount": len(self.conflicts),
            "entries": [
                {
                    "entryId": e.entry_id,
                    "title": e.title,
                    "content": e.content,
                    "scopeGlobs": e.scope_globs,
                    "tags": e.tags,
                    "updatedAt": e.updated_at,
                    "originIde": e.origin_ide,
                }
                for e in self.entries
            ],
            "tombstones": [
                {
                    "entryId": t.entry_id,
                    "updatedAt": t.updated_at,
                    "originIde": t.origin_ide,
                }
                for t in self.tombstones
            ],
            "conflicts": [
                {
                    "entryId": c.entry_id,
                    "kind": c.kind,
                    "ideA": c.ide_a,
                    "ideB": c.ide_b,
                    "tsA": c.ts_a,
                    "tsB": c.ts_b,
                    "message": c.message,
                }
                for c in self.conflicts
            ],
            "rendered": {fmt.value: txt for fmt, txt in self.rendered.items()},
        }


_AGENTS_META_RE = re.compile(r"<!--\s*sync:([^>]+?)\s*-->")
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_KV_RE = re.compile(r"(\w+)=([^\s]+)")
_CLAUDE_BLOCK_RE = re.compile(
    r"<memory\s+([^>]+?)>(.*?)</memory>",
    re.DOTALL | re.IGNORECASE,
)
_ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_CURSOR_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)

_POLARITY_PAIRS: Tuple[Tuple[str, re.Pattern, re.Pattern], ...] = (
    ("indentation", re.compile(r"\buse\s+spaces\b", re.I), re.compile(r"\buse\s+tabs\b", re.I)),
    ("package_manager", re.compile(r"\buse\s+uv\b|\buse\s+pip\b", re.I), re.compile(r"\buse\s+poetry\b|\buse\s+conda\b", re.I)),
    ("quotes", re.compile(r"\bsingle\s+quotes\b", re.I), re.compile(r"\bdouble\s+quotes\b", re.I)),
    ("tests", re.compile(r"\balways\s+run\s+tests\b", re.I), re.compile(r"\bskip\s+tests\b", re.I)),
)


def _parse_meta_kv(meta_str: str) -> Dict[str, str]:
    return {k: v for k, v in _KV_RE.findall(meta_str)}


def parse_agents_md(text: str, default_ts: float = 0.0) -> List[MemoryEntry]:
    """Parse AGENTS.md headings and bullet directives with optional <!-- sync:... --> metadata."""
    entries: List[MemoryEntry] = []
    current_section = "General"
    current_scope: List[str] = []

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        hm = _HEADING_RE.match(s)
        if hm:
            heading = hm.group(2)
            if heading.lower().startswith("scope:"):
                raw_scope = heading.split(":", 1)[1].strip()
                current_scope = [p.strip() for p in raw_scope.split(",") if p.strip()]
            else:
                current_section = heading
            continue
        if s.startswith(("- ", "* ")):
            body = s[2:].strip()
            meta: Dict[str, str] = {}
            mm = _AGENTS_META_RE.search(body)
            if mm:
                meta = _parse_meta_kv(mm.group(1))
                body = _AGENTS_META_RE.sub("", body).strip()
            eid = meta.get("id") or _stable_entry_id(current_section, body)
            ts = parse_timestamp(meta.get("ts", default_ts))
            scope = [p for p in meta.get("scope", "").split(",") if p] or list(current_scope)
            tags = [t for t in meta.get("tags", "").split(",") if t]
            deleted = meta.get("deleted", "false").lower() == "true"
            entries.append(MemoryEntry(
                entry_id=eid,
                title=meta.get("title", current_section),
                content=body,
                scope_globs=scope,
                tags=tags,
                updated_at=ts,
                origin_ide=meta.get("origin", MemoryFormat.AGENTS_MD.value),
                deleted=deleted,
            ))
    return entries


def parse_claude_md(text: str, default_ts: float = 0.0) -> List[MemoryEntry]:
    """Parse CLAUDE.md XML-style <memory ...> blocks and fallback markdown bullets."""
    entries: List[MemoryEntry] = []
    consumed_spans: List[Tuple[int, int]] = []
    for m in _CLAUDE_BLOCK_RE.finditer(text):
        consumed_spans.append(m.span())
        attrs = dict(_ATTR_RE.findall(m.group(1)))
        body = m.group(2).strip()
        title = attrs.get("title", "Claude Rule")
        eid = attrs.get("id") or _stable_entry_id(title, body)
        scope = [p.strip() for p in attrs.get("scope", "").split(",") if p.strip()]
        tags = [t.strip() for t in attrs.get("tags", "").split(",") if t.strip()]
        ts = parse_timestamp(attrs.get("ts", default_ts))
        deleted = attrs.get("deleted", "false").lower() == "true"
        entries.append(MemoryEntry(
            entry_id=eid,
            title=title,
            content=body,
            scope_globs=scope,
            tags=tags,
            updated_at=ts,
            origin_ide=attrs.get("origin", MemoryFormat.CLAUDE_MD.value),
            deleted=deleted,
        ))

    # Parse any remaining markdown bullet lines outside <memory> blocks
    leftover_parts: List[str] = []
    pos = 0
    for start, end in consumed_spans:
        leftover_parts.append(text[pos:start])
        pos = end
    leftover_parts.append(text[pos:])
    leftover = "\n".join(leftover_parts)
    if leftover.strip():
        for e in parse_agents_md(leftover, default_ts=default_ts):
            entries.append(MemoryEntry(
                entry_id=e.entry_id,
                title=e.title,
                content=e.content,
                scope_globs=e.scope_globs,
                tags=e.tags,
                updated_at=e.updated_at,
                origin_ide=MemoryFormat.CLAUDE_MD.value,
                deleted=e.deleted,
            ))
    return entries


def parse_cursorrules(text: str, default_ts: float = 0.0) -> List[MemoryEntry]:
    """Parse .cursorrules / .mdc frontmatter + rule blocks."""
    global_globs: List[str] = []
    body_text = text
    fm = _CURSOR_FRONTMATTER_RE.match(text.strip())
    if fm:
        header, body_text = fm.group(1), fm.group(2)
        for line in header.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip().lower() == "globs":
                    global_globs = [g.strip() for g in v.strip().strip("[]").split(",") if g.strip()]

    entries: List[MemoryEntry] = []
    current_title = "Cursor Rules"
    for line in body_text.splitlines():
        s = line.strip()
        if not s:
            continue
        hm = _HEADING_RE.match(s)
        if hm:
            current_title = hm.group(2)
            continue
        if s.startswith(("- ", "* ")):
            rule_text = s[2:].strip()
        elif s.startswith("#"):
            continue
        else:
            rule_text = s

        meta: Dict[str, str] = {}
        # Support trailing [sync:id=... ts=...] or <!-- sync:... -->
        tag_m = re.search(r"\[sync:([^\]]+)\]\s*$", rule_text)
        if tag_m:
            meta = _parse_meta_kv(tag_m.group(1))
            rule_text = rule_text[:tag_m.start()].strip()
        else:
            cm = _AGENTS_META_RE.search(rule_text)
            if cm:
                meta = _parse_meta_kv(cm.group(1))
                rule_text = _AGENTS_META_RE.sub("", rule_text).strip()

        eid = meta.get("id") or _stable_entry_id(current_title, rule_text)
        scope = [p for p in meta.get("scope", "").split(",") if p] or list(global_globs)
        tags = [t for t in meta.get("tags", "").split(",") if t]
        ts = parse_timestamp(meta.get("ts", default_ts))
        deleted = meta.get("deleted", "false").lower() == "true"
        entries.append(MemoryEntry(
            entry_id=eid,
            title=meta.get("title", current_title),
            content=rule_text,
            scope_globs=scope,
            tags=tags,
            updated_at=ts,
            origin_ide=meta.get("origin", MemoryFormat.CURSORRULES.value),
            deleted=deleted,
        ))
    return entries


def render_agents_md(entries: Sequence[MemoryEntry]) -> str:
    """Serialize MemoryEntry items into AGENTS.md format with sync metadata comments."""
    lines = ["# AGENTS.md", ""]
    by_title: Dict[str, List[MemoryEntry]] = {}
    for e in entries:
        by_title.setdefault(e.title or "General", []).append(e)
    for title, group in by_title.items():
        lines.append(f"## {title}")
        for e in group:
            meta_parts = [f"id={e.entry_id}", f"ts={int(e.updated_at) if e.updated_at.is_integer() else e.updated_at}"]
            if e.scope_globs:
                meta_parts.append(f"scope={','.join(e.scope_globs)}")
            if e.tags:
                meta_parts.append(f"tags={','.join(e.tags)}")
            meta_parts.append(f"origin={e.origin_ide}")
            lines.append(f"- {e.content} <!-- sync:{' '.join(meta_parts)} -->")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_claude_md(entries: Sequence[MemoryEntry]) -> str:
    """Serialize MemoryEntry items into CLAUDE.md format with <memory> tags."""
    lines = ["# CLAUDE.md", ""]
    for e in entries:
        ts_val = int(e.updated_at) if e.updated_at.is_integer() else e.updated_at
        attrs = [
            f'id="{e.entry_id}"',
            f'title="{e.title}"',
            f'ts="{ts_val}"',
            f'origin="{e.origin_ide}"',
        ]
        if e.scope_globs:
            attrs.append(f'scope="{",".join(e.scope_globs)}"')
        if e.tags:
            attrs.append(f'tags="{",".join(e.tags)}"')
        lines.append(f"<memory {' '.join(attrs)}>")
        lines.append(e.content)
        lines.append("</memory>")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_cursorrules(entries: Sequence[MemoryEntry]) -> str:
    """Serialize MemoryEntry items into .cursorrules / .mdc format."""
    all_globs = sorted({g for e in entries for g in e.scope_globs})
    lines = ["---", f"globs: [{', '.join(all_globs)}]" if all_globs else "globs: []", "alwaysApply: true", "---", ""]
    by_title: Dict[str, List[MemoryEntry]] = {}
    for e in entries:
        by_title.setdefault(e.title or "Cursor Rules", []).append(e)
    for title, group in by_title.items():
        lines.append(f"## {title}")
        for e in group:
            ts_val = int(e.updated_at) if e.updated_at.is_integer() else e.updated_at
            meta_parts = [f"id={e.entry_id}", f"ts={ts_val}", f"origin={e.origin_ide}"]
            if e.scope_globs:
                meta_parts.append(f"scope={','.join(e.scope_globs)}")
            if e.tags:
                meta_parts.append(f"tags={','.join(e.tags)}")
            lines.append(f"- {e.content} [sync:{' '.join(meta_parts)}]")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


class LWWMemoryMerger:
    """Merges memory replicas via LWW-element-set semantics and flags concurrent/semantic conflicts."""

    def __init__(self, concurrent_window_s: float = 5.0) -> None:
        self.concurrent_window_s = concurrent_window_s

    def merge(self, replicas: Sequence[Sequence[MemoryEntry]]) -> Tuple[List[MemoryEntry], List[MemoryEntry], List[MemoryConflict]]:
        grouped: Dict[str, List[MemoryEntry]] = {}
        for rep in replicas:
            for entry in rep:
                grouped.setdefault(entry.entry_id, []).append(entry)

        active: List[MemoryEntry] = []
        tombstones: List[MemoryEntry] = []
        conflicts: List[MemoryConflict] = []

        for eid in sorted(grouped):
            versions = grouped[eid]
            winner = max(versions, key=lambda e: e.lww_key())
            if winner.deleted:
                tombstones.append(winner)
            else:
                active.append(winner)

            # Detect concurrent divergent edits across different origin IDEs
            for i in range(len(versions)):
                for j in range(i + 1, len(versions)):
                    a, b = versions[i], versions[j]
                    if a.origin_ide != b.origin_ide and (
                        a.content.strip() != b.content.strip() or a.deleted != b.deleted
                    ):
                        if abs(a.updated_at - b.updated_at) <= self.concurrent_window_s:
                            conflicts.append(MemoryConflict(
                                entry_id=eid,
                                kind="CONCURRENT_LWW_COLLISION",
                                ide_a=a.origin_ide,
                                ide_b=b.origin_ide,
                                ts_a=a.updated_at,
                                ts_b=b.updated_at,
                                message=f"Concurrent edit on {eid} between {a.origin_ide} and {b.origin_ide}",
                            ))

        # Detect cross-entry opposing rule polarities among active entries
        for topic, pat_a, pat_b in _POLARITY_PAIRS:
            hits_a = [e for e in active if pat_a.search(e.content)]
            hits_b = [e for e in active if pat_b.search(e.content)]
            if hits_a and hits_b:
                ea, eb = hits_a[0], hits_b[0]
                conflicts.append(MemoryConflict(
                    entry_id=f"{ea.entry_id}<>{eb.entry_id}",
                    kind="SEMANTIC_POLARITY_CONFLICT",
                    ide_a=ea.origin_ide,
                    ide_b=eb.origin_ide,
                    ts_a=ea.updated_at,
                    ts_b=eb.updated_at,
                    message=f"Opposing {topic} directives between {ea.entry_id} and {eb.entry_id}",
                ))

        return active, tombstones, conflicts


class MemorySyncCodec:
    """High-level bidirectional parser, LWW-element-set merger, and renderer."""

    def __init__(self, concurrent_window_s: float = 5.0) -> None:
        self.merger = LWWMemoryMerger(concurrent_window_s=concurrent_window_s)

    def sync_texts(
        self,
        agents_md: Optional[str] = None,
        claude_md: Optional[str] = None,
        cursorrules: Optional[str] = None,
    ) -> SyncReport:
        replicas: List[List[MemoryEntry]] = []
        if agents_md is not None:
            replicas.append(parse_agents_md(agents_md))
        if claude_md is not None:
            replicas.append(parse_claude_md(claude_md))
        if cursorrules is not None:
            replicas.append(parse_cursorrules(cursorrules))

        active, tombstones, conflicts = self.merger.merge(replicas)
        rendered = {
            MemoryFormat.AGENTS_MD: render_agents_md(active),
            MemoryFormat.CLAUDE_MD: render_claude_md(active),
            MemoryFormat.CURSORRULES: render_cursorrules(active),
        }
        return SyncReport(
            entries=active,
            tombstones=tombstones,
            conflicts=conflicts,
            rendered=rendered,
        )
