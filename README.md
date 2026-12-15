# TranscriptVaultBaran - keep your agent sessions forever

**Agent transcripts get overwritten, archived sessions become unreachable, and a quota limit kills the resume. This tool mirrors Claude / Codex / Cursor session folders into a local vault (content-addressed backup + SQLite index + Markdown), searches thousands of old sessions, and builds a resume pack for a new agent in seconds.**

```bash
python3 transcriptvault.py mirror --once
python3 transcriptvault.py mirror --interval 10
python3 transcriptvault.py search invoice --project acme
python3 transcriptvault.py resume --project acme --out resume-pack.md
python3 transcriptvault.py stats
python3 transcriptvault.py demo
```

Python 3.8+ standard library only. No network.

## The problem it solves

A session is the most valuable artifact an agent produces, and it is the least protected: a file is overwritten, a project is archived, a quota limit stops the run and the context is gone. The vault keeps every version it has seen, indexed and searchable, so resuming is a lookup instead of a memory exercise.

## What you get

- **`mirror`** - polls `~/.claude/projects`, `~/.codex/sessions`, `~/.cursor` (or your own `--source`), de-duplicates by SHA-256, copies the raw file into `vault/files/`, inserts sessions and turns into SQLite, and writes one Markdown copy per session.
- **`search <query>`** - case-insensitive full-text search over indexed turns, filtered by `--project`, with a context snippet and `--json`.
- **`resume`** - picks the latest session (or `--project` / `--session`), extracts the last user request, the last assistant answer, open tasks (`- [ ]`, TODO, FIXME), mentioned files and the evidence paths, and writes a paste-ready `resume-pack.md` with a suggested prompt.
- **`stats`** - sessions, turns, projects and backup size.
- **`--vault`** anywhere (default `~/.transcriptvault`).
- **No network, no account** - all local.

## Proof from this build

```
$ python3 transcriptvault.py demo
captured [acme-billing] claude/session-a.jsonl (3 turns)
captured [acme-billing] codex/session-b.jsonl (2 turns)
round: 2 new session(s), 2 total

search: [acme-billing] user Fix the invoice rounding bug in total()
search: [acme-billing] assistant I found it in src/invoice.py: rounding before tax.
search: [acme-billing] user also add a regression test - [ ] test_total_rounding

# Resume pack - acme-billing
**Last request (user):** The resume after a quota limit fails. Fix it.
**Last answer (assistant):** Added a resume pack writer and a CLI command.
```

**14/14 unit tests pass** (`python3 -m unittest discover -s tests -v`): safe file names, content extraction (text, tool_use, tool_result), Claude and Codex JSONL parsing, Markdown fallback, ingest (backup + index + Markdown), hash de-duplication, search and project filter, resume pack, empty vault, stats, mirror CLI, missing source (exit 2) and JSON search output.

## What's in the ZIP

`transcriptvault.py` (single file, stdlib only), the 14-test suite, README and MIT LICENSE.

## Requirements

Python 3.8+ standard library only. SQLite ships with Python.

## Honest scope

- Watching is **polling** (mtime is not needed - files are hashed), not inotify/FSEvents.
- The parser understands the common Claude/Codex JSONL shapes and falls back to raw Markdown; unknown formats are still backed up verbatim, but their turns may not be indexed.
- Cursor stores sessions in internal databases: point the vault at exported files, not at the live DB.
- The vault contains your transcripts - they can include sensitive text. It is local, but protect the folder and never commit it.
- The resume pack is a summary of the last state, not a full replay.

---

# العربية - TranscriptVaultBaran

**خزينة جلسات الوكلاء: نسخ احتياطي لحظي (بالاستقصاء الدوري) وفهرسة محلية وبحث واستكمال سريع.**

- **`mirror`**: يراقب مجلدات جلسات Claude/Codex/Cursor (أو `--source` خاصتك)، ويزيل التكرار بـSHA-256، وينسخ الملف الأصلي إلى `vault/files/`، ويفهرس الجلسات والأدوار في SQLite، ويكتب نسخة Markdown لكل جلسة.
- **`search`**: بحث نصي في آلاف الجلسات مع فلترة بالمشروع ومقتطف سياق و`--json`.
- **`resume`**: يأخذ آخر جلسة (أو `--project`/`--session`) ويستخرج آخر طلب، آخر إجابة، المهام المفتوحة (`- [ ]` · TODO · FIXME)، الملفات المذكورة، ومسارات الأدلة، ويكتب `resume-pack.md` جاهزاً للصق مع برومبت مقترح.
- **`stats`**: عدد الجلسات والأدوار والمشاريع وحجم النسخ.
- **14/14 اختباراً ناجحاً** · Python 3.8+ والمكتبة المعيارية فقط · بلا شبكة وبلا حساب.
- **النطاق بصدق:** المراقبة استقصاء دوري لا inotify؛ والمحلل يفهم الأشكال الشائعة ويحفظ غير المعروف كما هو؛ وقواعد Cursor الداخلية لا تُفكَّك فوجّهه لملفات مُصدَّرة؛ والخزينة تحتوي نصوصك الحساسة فاحمها ولا ترفعها إلى git؛ وملف الاستكمال ملخص للحالة الأخيرة لا إعادة تشغيل كامل.

---

**Support:** bug fixes free for one year - 📧 baranavisat@gmail.com · ☎️ / WhatsApp +90 531 326 37 22 · wa.me/905313263722
BTC: bc1q8dhtdrndxsl70e97t8grydfe6pjue37zrhzf6c · USDT-TRC20: TLWdTjqqogkXNEXGiPWsGdjFP6ioycxeWW

**License:** MIT © 2026 Baran Avisat - free to use, modify and redistribute with the copyright notice kept.

**Tags:** ai-agents, transcripts, backup, sqlite, markdown, session-search, resume, claude-code, codex, cursor, python, cli, offline
