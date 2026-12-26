"""SQLite: videos, clips, settings and the log. The website and the worker share this one file."""
import json
import sqlite3
import time
from contextlib import contextmanager

from clipper import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,                      -- link or uploaded file name, as shown to people
  input TEXT NOT NULL,                     -- link or path for the worker
  status TEXT NOT NULL DEFAULT 'queued',   -- queued | running | done | failed
  step TEXT, message TEXT, error TEXT, source TEXT, duration REAL,
  created_by TEXT, created_at REAL, finished_at REAL
);
CREATE TABLE IF NOT EXISTS clips (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id INTEGER NOT NULL REFERENCES videos(id),
  kind TEXT NOT NULL,                      -- speech | action
  parts TEXT NOT NULL,                     -- JSON [[start, end], ...] in source seconds
  words TEXT NOT NULL DEFAULT '[]',        -- JSON source words, used to rebuild captions
  cues TEXT NOT NULL DEFAULT '[]',         -- JSON captions on the clip timeline
  cues_edited INTEGER NOT NULL DEFAULT 0,  -- 1 = corrected by hand, never rebuild from words
  layout TEXT,                             -- JSON {top: [x,y,w,h], bottom: [x,y,w,h]} or NULL
  title TEXT NOT NULL DEFAULT '', reason TEXT, score REAL, editor_score REAL,
  status TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | rejected
  render_status TEXT NOT NULL DEFAULT 'queued',  -- queued | rendering | ready | failed
  render_error TEXT, revision INTEGER NOT NULL DEFAULT 0, file TEXT,
  decided_by TEXT, decided_at REAL, created_at REAL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, tag TEXT, msg TEXT);
"""


@contextmanager
def conn():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.DATA_DIR / "clipdesk.db", timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.executescript(SCHEMA)


def log(tag: str, msg: str):
    with conn() as c:
        c.execute("INSERT INTO logs (ts, tag, msg) VALUES (?, ?, ?)", (time.time(), tag, msg))


def get_setting(key, default=None):
    with conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(key, value):
    with conn() as c:
        c.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value, ensure_ascii=False)))
