"""CLI for Cross-IDE Memory Sync Codec."""
import argparse
import json
from typing import List, Optional
from .core import MemoryFormat, MemorySyncCodec

_DEMO_AGENTS = """# AGENTS.md
## Testing
- Always run unittest before pushing. <!-- sync:id=test-rule ts=100 origin=agents_md -->
"""

_DEMO_CLAUDE = """# CLAUDE.md
<memory id="test-rule" title="Testing" ts="200" scope="tests/**" origin="claude_md">
Always run python -m unittest discover before pushing.
</memory>
"""


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Sync memory rules between AGENTS.md, CLAUDE.md, and .cursorrules")
    parser.add_argument("--agents-md", help="Path to AGENTS.md")
    parser.add_argument("--claude-md", help="Path to CLAUDE.md")
    parser.add_argument("--cursorrules", help="Path to .cursorrules")
    parser.add_argument("--target", choices=[f.value for f in MemoryFormat], help="Print only rendered format")
    args = parser.parse_args(argv)

    def _read(path: Optional[str]) -> Optional[str]:
        if not path:
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()

    agents_txt = _read(args.agents_md)
    claude_txt = _read(args.claude_md)
    cursor_txt = _read(args.cursorrules)

    if agents_txt is None and claude_txt is None and cursor_txt is None:
        agents_txt = _DEMO_AGENTS
        claude_txt = _DEMO_CLAUDE

    report = MemorySyncCodec().sync_texts(
        agents_md=agents_txt,
        claude_md=claude_txt,
        cursorrules=cursor_txt,
    )
    if args.target:
        print(report.rendered[MemoryFormat(args.target)])
    else:
        print(json.dumps(report.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
