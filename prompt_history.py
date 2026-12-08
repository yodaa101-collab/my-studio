"""Prompt record for each saved image (Phase 12 step 3).

Added by Claude on 7 Dec 2026. Stores, next to Codex's image history in studio-library.local.sqlite3, a
separate table so the original user text is kept unchanged alongside the exact text that was sent.
Additive only: Codex's `history` and `characters` tables are not touched.
"""
from contextlib import closing
import json
import sqlite3
import time

SCHEMA = """CREATE TABLE IF NOT EXISTS prompts (
    output TEXT PRIMARY KEY, user_text TEXT NOT NULL, sent_text TEXT NOT NULL, mode TEXT NOT NULL,
    presets TEXT NOT NULL, engine TEXT NOT NULL, seed TEXT, plan TEXT NOT NULL, saved REAL NOT NULL)"""


def record(db_path, output, user_text, sent_text, mode, presets, engine, seed, plan_lines):
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(SCHEMA)
        db.execute("INSERT OR REPLACE INTO prompts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (str(output), user_text, sent_text, mode, json.dumps(presets), engine,
                    None if seed is None else str(seed), json.dumps(plan_lines, ensure_ascii=False), time.time()))


def lookup(db_path, output):
    with closing(sqlite3.connect(db_path)) as db:
        db.execute(SCHEMA)
        row = db.execute("SELECT user_text, sent_text, mode, presets, engine, seed, plan FROM prompts WHERE output=?",
                         (str(output),)).fetchone()
    if row is None:
        return None
    keys = ("user_text", "sent_text", "mode", "presets", "engine", "seed", "plan")
    data = dict(zip(keys, row))
    data["presets"], data["plan"] = json.loads(data["presets"]), json.loads(data["plan"])
    return data
