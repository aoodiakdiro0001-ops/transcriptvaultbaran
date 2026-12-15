# -*- coding: utf-8 -*-
"""Tests for transcriptvault.py - standard library only."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import transcriptvault as vault  # noqa: E402

CLAUDE = [
    {"type": "user", "cwd": "/Users/demo/acme-billing",
     "message": {"role": "user", "content": "Fix the invoice rounding bug in total()"}},
    {"type": "assistant",
     "message": {"role": "assistant", "content": [
         {"type": "text", "text": "Found it in src/invoice.py - rounding before tax."},
         {"type": "tool_use", "name": "read_file", "input": {"path": "src/invoice.py"}}]}},
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": "also add a regression test - [ ] test_total_rounding"}]}},
]
CODEX = [
    {"type": "message", "role": "user", "cwd": "/Users/demo/acme-billing",
     "content": [{"type": "text", "text": "Resume fails after a quota limit."}]},
    {"type": "message", "role": "assistant",
     "content": [{"type": "text", "text": "Added a resume pack writer."}]},
]


def write_session(folder, name, entries):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return path


class TranscriptVaultTests(unittest.TestCase):
    def test_safe_name(self):
        self.assertEqual(vault.safe_name("acme billing/v2"), "acme-billing-v2")
        self.assertEqual(vault.safe_name(""), "unknown")
        self.assertLessEqual(len(vault.safe_name("x" * 200)), 60)

    def test_content_text(self):
        self.assertEqual(vault.content_text("hello"), "hello")
        text = vault.content_text([
            {"type": "text", "text": "a"},
            {"type": "tool_use", "name": "read_file", "input": {"path": "x.py"}},
            {"type": "tool_result", "content": "result"}])
        self.assertIn("a", text)
        self.assertIn("tool: read_file", text)
        self.assertIn("tool_result: result", text)

    def test_parse_claude_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_session(tmp, "s.jsonl", CLAUDE)
            parsed = vault.parse_session(path)
        self.assertEqual(len(parsed["turns"]), 3)
        self.assertEqual(parsed["turns"][0][0], "user")
        self.assertEqual(parsed["project"], "acme-billing")

    def test_parse_codex_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_session(tmp, "c.jsonl", CODEX)
            parsed = vault.parse_session(path)
        self.assertEqual([role for role, _ in parsed["turns"]], ["user", "assistant"])

    def test_markdown_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.md")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# session\nsome text")
            parsed = vault.parse_session(path)
        self.assertEqual(parsed["turns"][0][0], "system")

    def test_ingest_creates_backup_index_and_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = write_session(os.path.join(tmp, "src"), "s.jsonl", CLAUDE)
            vault_dir = os.path.join(tmp, "vault")
            conn = vault.open_vault(vault_dir)
            result = vault.ingest(conn, vault_dir, source)
            conn.close()
            self.assertIsNotNone(result)
            self.assertEqual(result["turns"], 3)
            self.assertTrue(os.path.isfile(result["backup"]))
            self.assertTrue(os.path.isfile(result["markdown"]))

    def test_ingest_deduplicates_by_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = write_session(os.path.join(tmp, "src"), "s.jsonl", CLAUDE)
            vault_dir = os.path.join(tmp, "vault")
            conn = vault.open_vault(vault_dir)
            self.assertIsNotNone(vault.ingest(conn, vault_dir, source))
            self.assertIsNone(vault.ingest(conn, vault_dir, source))
            conn.close()

    def _populate(self, tmp):
        source = write_session(os.path.join(tmp, "src"), "s.jsonl", CLAUDE)
        write_session(os.path.join(tmp, "src"), "c.jsonl", CODEX)
        vault_dir = os.path.join(tmp, "vault")
        with contextlib.redirect_stdout(io.StringIO()):
            vault.mirror(vault_dir, [os.path.join(tmp, "src")], once=True)
        return vault_dir

    def test_search_and_project_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault_dir = self._populate(tmp)
            hits = vault.search(vault_dir, "rounding")
            self.assertTrue(hits)
            self.assertEqual(vault.search(vault_dir, "rounding", project="nope"), [])
            self.assertEqual(vault.search(vault_dir, "rounding",
                                          project="acme-billing")[0]["role"], "user")

    def test_resume_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault_dir = self._populate(tmp)
            text, error = vault.resume_pack(vault_dir, project="acme-billing")
        self.assertIsNone(error)
        self.assertIn("test_total_rounding", text)
        self.assertIn("src/invoice.py", text)
        self.assertIn("Suggested prompt", text)

    def test_resume_without_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            text, error = vault.resume_pack(os.path.join(tmp, "vault"))
        self.assertIsNone(text)
        self.assertIn("no session", error)

    def test_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault_dir = self._populate(tmp)
            info = vault.stats(vault_dir)
        self.assertEqual(info["sessions"], 2)
        self.assertIn("acme-billing", info["projects"])
        self.assertGreater(info["turns"], 0)

    def test_mirror_main_and_missing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "src")
            write_session(source, "s.jsonl", CLAUDE)
            vdir = os.path.join(tmp, "vault")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(vault.main(
                    ["mirror", "--once", "--source", source, "--vault", vdir]), 0)
            self.assertIn("captured", out.getvalue())
            with contextlib.redirect_stderr(io.StringIO()), \
                    mock.patch.object(vault, "DEFAULT_SOURCES", []):
                self.assertEqual(vault.main(
                    ["mirror", "--once", "--source", os.path.join(tmp, "nope"),
                     "--vault", vdir]), 2)

    def test_search_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault_dir = self._populate(tmp)
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertEqual(vault.main(
                    ["search", "rounding", "--vault", vault_dir, "--json"]), 0)
            rows = json.loads(buffer.getvalue())
        self.assertTrue(rows)

    def test_demo(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(vault.main(["demo"]), 0)
        text = buffer.getvalue()
        self.assertIn("search:", text)
        self.assertIn("Resume pack", text)


if __name__ == "__main__":
    unittest.main()
