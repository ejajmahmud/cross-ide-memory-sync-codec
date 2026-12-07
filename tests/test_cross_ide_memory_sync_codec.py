import contextlib
import io
import json
import os
import tempfile
import unittest
from cross_ide_memory_sync_codec import (
    MemoryEntry,
    MemoryFormat,
    MemorySyncCodec,
    parse_agents_md,
    parse_claude_md,
    parse_cursorrules,
)
from cross_ide_memory_sync_codec.cli import main


class TestCrossIdeMemorySyncCodec(unittest.TestCase):
    def test_bidirectional_round_trip_across_all_three_formats(self):
        agents = "# AGENTS.md\n## Style\n- Always use 4 spaces. <!-- sync:id=r1 ts=150 scope=src/** -->\n"
        rep1 = MemorySyncCodec().sync_texts(agents_md=agents)
        claude_out = rep1.rendered[MemoryFormat.CLAUDE_MD]
        cursor_out = rep1.rendered[MemoryFormat.CURSORRULES]

        p_claude = parse_claude_md(claude_out)
        p_cursor = parse_cursorrules(cursor_out)
        self.assertEqual(p_claude[0].entry_id, "r1")
        self.assertEqual(p_cursor[0].entry_id, "r1")
        self.assertEqual(p_cursor[0].scope_globs, ["src/**"])

    def test_lww_winner_selects_latest_timestamp(self):
        agents = "# AGENTS.md\n## Rules\n- Old rule text <!-- sync:id=k1 ts=100 origin=agents_md -->\n"
        claude = '<memory id="k1" title="Rules" ts="250" origin="claude_md">Newer rule text</memory>\n'
        rep = MemorySyncCodec().sync_texts(agents_md=agents, claude_md=claude)
        self.assertEqual(len(rep.entries), 1)
        self.assertEqual(rep.entries[0].content, "Newer rule text")
        self.assertEqual(rep.entries[0].origin_ide, "claude_md")

    def test_tombstone_deletes_older_active_entry(self):
        agents = "# AGENTS.md\n## Rules\n- Keep me <!-- sync:id=d1 ts=100 origin=agents_md -->\n"
        claude = '<memory id="d1" title="Rules" ts="300" deleted="true" origin="claude_md">Keep me</memory>\n'
        rep = MemorySyncCodec().sync_texts(agents_md=agents, claude_md=claude)
        self.assertEqual(len(rep.entries), 0)
        self.assertEqual(len(rep.tombstones), 1)

    def test_detects_concurrent_edit_and_polarity_conflicts(self):
        agents = "# AGENTS.md\n## Style\n- Always use spaces. <!-- sync:id=c1 ts=500 origin=agents_md -->\n"
        cursor = "---\nglobs: []\n---\n## Style\n- Always use tabs. [sync:id=c1 ts=501 origin=cursorrules]\n"
        rep = MemorySyncCodec(concurrent_window_s=5.0).sync_texts(agents_md=agents, cursorrules=cursor)
        self.assertTrue(any(c.kind == "CONCURRENT_LWW_COLLISION" for c in rep.conflicts))

        # Different IDs with opposing polarity
        agents2 = "# AGENTS.md\n## Style\n- Always use spaces. <!-- sync:id=s1 ts=100 origin=agents_md -->\n"
        claude2 = '<memory id="s2" title="Style" ts="200" origin="claude_md">Always use tabs.</memory>\n'
        rep2 = MemorySyncCodec().sync_texts(agents_md=agents2, claude_md=claude2)
        self.assertTrue(any(c.kind == "SEMANTIC_POLARITY_CONFLICT" for c in rep2.conflicts))

    def test_parses_plain_unannotated_cursorrules_deterministically(self):
        raw = "---\nglobs: [src/*.py]\n---\n## Python\n- Write type annotations.\n"
        entries = parse_cursorrules(raw, default_ts=42.0)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].scope_globs, ["src/*.py"])
        self.assertTrue(entries[0].entry_id.startswith("mem-"))

    def test_cli_demo_and_file_target_output(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["activeCount"], 1)

        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
            fh.write("# AGENTS.md\n## Ops\n- Pin deps <!-- sync:id=p1 ts=10 -->\n")
            path = fh.name
        try:
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = main(["--agents-md", path, "--target", "claude_md"])
            self.assertEqual(rc2, 0)
            self.assertIn('<memory id="p1"', buf2.getvalue())
        finally:
            os.remove(path)


if __name__ == "__main__":
    unittest.main()
