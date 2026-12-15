#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""transcriptvault.py - back up, index and resume agent sessions.

Mirrors Claude / Codex / Cursor session folders into a local vault:
a content-addressed backup of every file, a SQLite index, and one Markdown
copy per session. Then you can search thousands of old sessions and build a
resume pack for a new agent in seconds.

Python 3.8+ standard library only. No network.

Usage:
    python3 transcriptvault.py mirror --once
    python3 transcriptvault.py mirror --interval 10
    python3 transcriptvault.py search invoice --project acme
    python3 transcriptvault.py resume --project acme --out resume-pack.md
    python3 transcriptvault.py stats
    python3 transcriptvault.py demo
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time

VERSION = "1.0.0"
DEFAULT_VAULT = os.path.expanduser("~/.transcriptvault")
DEFAULT_SOURCES = ["~/.claude/projects", "~/.codex/sessions", "~/.cursor"]
SESSION_EXT = (".jsonl", ".json", ".md")
MAX_FILE_BYTES = 20 * 1024 * 1024
ROLES = ("user", "assistant", "system")


# ------------------------------------------------------------------- helpers
def safe_name(value, limit=60):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip("-")
    return cleaned[:limit] or "unknown"


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif item.get("type") == "tool_use":
                    parts.append("tool: %s %s" % (
                        item.get("name", ""),
                        json.dumps(item.get("input", {}), ensure_ascii=False)[:300]))
                elif item.get("type") == "tool_result":
                    inner = item.get("content")
                    if isinstance(inner, str):
                        parts.append("tool_result: " + inner[:300])
        return "\n".join(parts)
    return ""


def parse_session(path, limit_turns=400):
    """Generic Claude/Codex-style JSONL parser plus markdown fallback."""
    turns = []
    project = None
    cwd = None
    if path.lower().endswith(".md"):
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            text = fh.read(MAX_FILE_BYTES)
        return {"turns": [("system", text[:20000])],
                "project": os.path.basename(os.path.dirname(path)), "cwd": None}

    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if len(turns) >= limit_turns:
                break
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            if cwd is None:
                candidate = entry.get("cwd") or entry.get("working_directory")
                if isinstance(candidate, str):
                    cwd = candidate
            message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
            role = entry.get("role") or message.get("role") or entry.get("type")
            content = entry.get("content")
            if content is None:
                content = message.get("content")
            if content is None:
                content = entry.get("text")
            text = content_text(content)
            if role in ROLES and text.strip():
                turns.append((role, text.strip()[:8000]))
    if cwd:
        project = os.path.basename(cwd.rstrip("/")) or cwd
    if not project:
        project = os.path.basename(os.path.dirname(path))
    return {"turns": turns, "project": project or "unknown", "cwd": cwd}


def iter_session_files(source):
    if not os.path.isdir(source):
        return
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            if not name.lower().endswith(SESSION_EXT):
                continue
            full = os.path.join(dirpath, name)
            try:
                if os.path.isfile(full) and os.path.getsize(full) <= MAX_FILE_BYTES:
                    yield full
            except OSError:
                continue


# --------------------------------------------------------------------- vault
SCHEMA = """
create table if not exists sessions (
  id integer primary key autoincrement,
  source_path text not null,
  file_hash text not null unique,
  project text,
  size integer,
  mtime real,
  captured_at text,
  turns integer,
  preview text,
  backup_path text
);
create table if not exists turns (
  id integer primary key autoincrement,
  session_id integer not null references sessions(id) on delete cascade,
  role text,
  text text
);
create index if not exists turns_session on turns(session_id);
"""


def open_vault(path):
    os.makedirs(os.path.join(path, "files"), exist_ok=True)
    os.makedirs(os.path.join(path, "sessions"), exist_ok=True)
    conn = sqlite3.connect(os.path.join(path, "vault.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def write_markdown(vault, row, turns):
    folder = os.path.join(vault, "sessions", safe_name(row["project"]))
    os.makedirs(folder, exist_ok=True)
    stamp = str(row["captured_at"]).replace(":", "-")
    name = "%s-%s.md" % (stamp, safe_name(os.path.basename(row["source_path"]), 40))
    path = os.path.join(folder, name)
    lines = ["# Session: %s" % row["project"], "",
             "- source: `%s`" % row["source_path"],
             "- captured: %s" % row["captured_at"],
             "- backup: `%s`" % row["backup_path"], ""]
    for role, text in turns:
        lines.append("## %s" % role)
        lines.append("")
        lines.append(text)
        lines.append("")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return path


def ingest(conn, vault, source_path, root=None):
    digest = sha256_file(source_path)
    if conn.execute("select 1 from sessions where file_hash = ?", (digest,)).fetchone():
        return None
    parsed = parse_session(source_path)
    if not parsed["turns"]:
        return None
    backup = os.path.join(vault, "files",
                          digest[:16] + os.path.splitext(source_path)[1].lower())
    shutil.copy2(source_path, backup)
    info = os.stat(source_path)
    captured = time.strftime("%Y-%m-%dT%H:%M:%S")
    preview = next((text for role, text in parsed["turns"] if role == "user"),
                   parsed["turns"][0][1])[:200]
    cursor = conn.execute(
        "insert into sessions (source_path, file_hash, project, size, mtime, "
        "captured_at, turns, preview, backup_path) values (?,?,?,?,?,?,?,?,?)",
        (source_path, digest, parsed["project"], info.st_size, info.st_mtime,
         captured, len(parsed["turns"]), preview, backup))
    session_id = cursor.lastrowid
    conn.executemany("insert into turns (session_id, role, text) values (?,?,?)",
                     [(session_id, role, text) for role, text in parsed["turns"]])
    conn.commit()
    row = conn.execute("select * from sessions where id = ?", (session_id,)).fetchone()
    markdown = write_markdown(vault, row, parsed["turns"])
    return {"id": session_id, "project": parsed["project"], "turns": len(parsed["turns"]),
            "markdown": markdown, "backup": backup}


def resolve_sources(extra, use_defaults=True):
    sources = []
    if use_defaults:
        sources.extend(os.path.expanduser(path) for path in DEFAULT_SOURCES)
    sources.extend(os.path.abspath(path) for path in (extra or []))
    seen, result = set(), []
    for source in sources:
        if source not in seen and os.path.isdir(source):
            seen.add(source)
            result.append(source)
    return result


def mirror(vault, sources, once=True, interval=10):
    conn = open_vault(vault)
    total = 0
    try:
        while True:
            captured = 0
            for source in sources:
                for path in iter_session_files(source):
                    result = ingest(conn, vault, path, source)
                    if result:
                        captured += 1
                        total += 1
                        print("captured [%s] %s (%d turns)" % (
                            result["project"], os.path.relpath(path, source),
                            result["turns"]))
            print("round: %d new session(s), %d total" % (captured, total))
            if once:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        print("stopped")
    finally:
        conn.close()
    return total


# -------------------------------------------------------------------- search
def search(vault, query, project=None, limit=20):
    conn = open_vault(vault)
    sql = ("select s.project, s.source_path, s.captured_at, t.role, t.text "
           "from turns t join sessions s on s.id = t.session_id where t.text like ?")
    params = ["%" + query + "%"]
    if project:
        sql += " and s.project = ?"
        params.append(project)
    sql += " order by s.id desc, t.id limit ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def snippet(text, query, radius=70):
    index = text.lower().find(query.lower())
    if index < 0:
        return text[:160]
    start = max(0, index - radius)
    end = min(len(text), index + len(query) + radius)
    return ("…" if start else "") + text[start:end].replace("\n", " ") + (
        "…" if end < len(text) else "")


# -------------------------------------------------------------------- resume
def resume_pack(vault, project=None, session=None, out=None):
    conn = open_vault(vault)
    if session:
        row = conn.execute("select * from sessions where id = ?", (session,)).fetchone()
    elif project:
        row = conn.execute("select * from sessions where project = ? order by id desc limit 1",
                           (project,)).fetchone()
    else:
        row = conn.execute("select * from sessions order by id desc limit 1").fetchone()
    if not row:
        conn.close()
        return None, "no session found - run mirror first"

    turns = conn.execute("select role, text from turns where session_id = ? order by id",
                         (row["id"],)).fetchall()
    conn.close()

    last_user = next((text for role, text in reversed(turns) if role == "user"), "")
    last_assistant = next((text for role, text in reversed(turns) if role == "assistant"), "")
    tasks = []
    files = set()
    for role, text in turns:
        for match in re.finditer(r"(?:- \[ \]\s*|TODO[:\s]+|FIXME[:\s]+)([^\n]{3,160})",
                                 text, re.I):
            tasks.append(match.group(1).strip())
        for match in re.finditer(r"(?:^|\s)([\w./-]+\.(?:py|ts|tsx|js|jsx|go|rs|md|json|sql|sh))",
                                 text):
            candidate = match.group(1)
            if "/" in candidate or candidate.startswith("."):
                files.add(candidate)

    lines = ["# Resume pack - %s" % row["project"], "",
             "> Paste this into a new agent session. Generated %s from session #%d."
             % (time.strftime("%Y-%m-%d %H:%M"), row["id"]), "",
             "## Where it stopped", "",
             "**Last request (user):**", "", last_user or "(none)", "",
             "**Last answer (assistant):**", "", last_assistant[:1500] or "(none)", ""]
    if tasks:
        lines += ["## Open tasks", ""] + ["- " + task for task in tasks[:12]] + [""]
    if files:
        lines += ["## Files mentioned", ""] + ["- " + item for item in sorted(files)[:15]] + [""]
    lines += ["## Evidence", "",
              "- vault backup: `%s`" % row["backup_path"],
              "- original: `%s`" % row["source_path"],
              "- captured: %s" % row["captured_at"], "",
              "## Suggested prompt", "",
              "Continue this project. Last request: \"%s\". "
              "Open tasks: %d. Start by reading the files above." % (
                  last_user[:200].replace('"', "'"), len(tasks)), ""]
    text = "\n".join(lines)
    if out:
        folder = os.path.dirname(os.path.abspath(out))
        os.makedirs(folder, exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
    return text, None


def stats(vault):
    conn = open_vault(vault)
    sessions = conn.execute("select count(*) from sessions").fetchone()[0]
    turns = conn.execute("select count(*) from turns").fetchone()[0]
    projects = [row[0] for row in conn.execute(
        "select distinct project from sessions order by project").fetchall()]
    size = 0
    files_dir = os.path.join(vault, "files")
    for name in os.listdir(files_dir):
        try:
            size += os.path.getsize(os.path.join(files_dir, name))
        except OSError:
            continue
    conn.close()
    return {"sessions": sessions, "turns": turns, "projects": projects,
            "backup_bytes": size, "vault": vault}


# ---------------------------------------------------------------------- demo
DEMO_CLAUDE = [
    {"type": "user", "cwd": "/Users/demo/acme-billing",
     "message": {"role": "user", "content": "Fix the invoice rounding bug in total()"}},
    {"type": "assistant",
     "message": {"role": "assistant", "content": [
         {"type": "text", "text": "I found it in src/invoice.py: rounding before tax."},
         {"type": "tool_use", "name": "read_file", "input": {"path": "src/invoice.py"}}]}},
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": "also add a regression test - [ ] test_total_rounding"}]}},
]
DEMO_CODEX = [
    {"type": "message", "role": "user", "cwd": "/Users/demo/acme-billing",
     "content": [{"type": "text", "text": "The resume after a quota limit fails. Fix it."}]},
    {"type": "message", "role": "assistant",
     "content": [{"type": "text", "text": "Added a resume pack writer and a CLI command."}]},
]


def demo():
    with tempfile.TemporaryDirectory() as tmp:
        source = os.path.join(tmp, "source", "claude")
        os.makedirs(source)
        with open(os.path.join(source, "session-a.jsonl"), "w", encoding="utf-8") as fh:
            for entry in DEMO_CLAUDE:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        codex = os.path.join(tmp, "source", "codex")
        os.makedirs(codex)
        with open(os.path.join(codex, "session-b.jsonl"), "w", encoding="utf-8") as fh:
            for entry in DEMO_CODEX:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        vault = os.path.join(tmp, "vault")
        mirror(vault, [os.path.join(tmp, "source")], once=True)
        print()
        for row in search(vault, "rounding"):
            print("search: [%s] %s %s" % (row["project"], row["role"],
                                         snippet(row["text"], "rounding")))
        print()
        text, error = resume_pack(vault, project="acme-billing")
        if error:
            print("resume error:", error)
        else:
            print(text[:900])
    return 0


# ----------------------------------------------------------------------- CLI
def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="transcriptvault.py",
        description="Back up, index and resume agent sessions (stdlib only).")
    parser.add_argument("--version", action="version", version="TranscriptVaultBaran " + VERSION)
    sub = parser.add_subparsers(dest="command")

    mirror_cmd = sub.add_parser("mirror", help="copy and index session folders")
    mirror_cmd.add_argument("--source", action="append", default=[])
    mirror_cmd.add_argument("--vault", default=DEFAULT_VAULT)
    mirror_cmd.add_argument("--once", action="store_true")
    mirror_cmd.add_argument("--interval", type=int, default=10)

    search_cmd = sub.add_parser("search", help="search indexed turns")
    search_cmd.add_argument("query")
    search_cmd.add_argument("--vault", default=DEFAULT_VAULT)
    search_cmd.add_argument("--project", default=None)
    search_cmd.add_argument("--limit", type=int, default=20)
    search_cmd.add_argument("--json", action="store_true")

    resume_cmd = sub.add_parser("resume", help="build a resume pack")
    resume_cmd.add_argument("--vault", default=DEFAULT_VAULT)
    resume_cmd.add_argument("--project", default=None)
    resume_cmd.add_argument("--session", type=int, default=None)
    resume_cmd.add_argument("--out", default=None)

    stats_cmd = sub.add_parser("stats", help="vault summary")
    stats_cmd.add_argument("--vault", default=DEFAULT_VAULT)

    sub.add_parser("demo", help="run the built-in example")

    args = parser.parse_args(argv)
    if args.command == "mirror":
        sources = resolve_sources(args.source)
        if not sources:
            print("no session folder found. Pass --source <dir>.", file=sys.stderr)
            return 2
        mirror(args.vault, sources, once=args.once, interval=args.interval)
        return 0
    if args.command == "search":
        rows = search(args.vault, args.query, args.project, args.limit)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            for row in rows:
                print("[%s] %s %s" % (row["project"], row["role"],
                                     snippet(row["text"], args.query)))
            print("\n%d hit(s)" % len(rows))
        return 0
    if args.command == "resume":
        text, error = resume_pack(args.vault, args.project, args.session, args.out)
        if error:
            print(error, file=sys.stderr)
            return 2
        if not args.out:
            print(text)
        else:
            print("written: " + args.out)
        return 0
    if args.command == "stats":
        print(json.dumps(stats(args.vault), ensure_ascii=False, indent=2))
        return 0
    if args.command == "demo":
        return demo()
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
