"""Cross-IDE Memory Sync Codec: bidirectional AGENTS.md, CLAUDE.md, and .cursorrules sync."""
from .core import (
    LWWMemoryMerger,
    MemoryConflict,
    MemoryEntry,
    MemoryFormat,
    MemorySyncCodec,
    SyncReport,
    parse_agents_md,
    parse_claude_md,
    parse_cursorrules,
    render_agents_md,
    render_claude_md,
    render_cursorrules,
)

__version__ = "0.1.0"
__all__ = [
    "LWWMemoryMerger",
    "MemoryConflict",
    "MemoryEntry",
    "MemoryFormat",
    "MemorySyncCodec",
    "SyncReport",
    "parse_agents_md",
    "parse_claude_md",
    "parse_cursorrules",
    "render_agents_md",
    "render_claude_md",
    "render_cursorrules",
]
