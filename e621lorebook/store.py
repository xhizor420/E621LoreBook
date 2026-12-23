"""Everything the tool remembers: pulled wikis, lorebooks and their entries, and AI answers."""

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS wikis (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL, hash TEXT NOT NULL,
    category TEXT NOT NULL, post_count INTEGER NOT NULL, other_names TEXT NOT NULL,
    aliases TEXT NOT NULL, links TEXT NOT NULL, updated_at TEXT NOT NULL,
    pulled_at REAL NOT NULL, raw TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS wikis_title ON wikis (title);
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS book_wikis (
    book_id INTEGER NOT NULL REFERENCES books ON DELETE CASCADE, wiki_id INTEGER NOT NULL,
    hash TEXT NOT NULL, PRIMARY KEY (book_id, wiki_id)
);
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    title TEXT NOT NULL, keys TEXT NOT NULL, secondary TEXT NOT NULL, content TEXT NOT NULL,
    ord INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, edited INTEGER NOT NULL DEFAULT 0,
    sources TEXT NOT NULL, flags TEXT NOT NULL, merged TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS entries_book ON entries (book_id);
CREATE TABLE IF NOT EXISTS answers (key TEXT PRIMARY KEY, response TEXT NOT NULL, created_at REAL NOT NULL);
"""
WIKI_JSON = ("other_names", "aliases", "links", "raw")
ENTRY_JSON = ("keys", "secondary", "sources", "flags", "merged")


class Store:
    def __init__(self, path):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(SCHEMA)

    def close(self):
        with self._lock:
            self._db.close()

    def _all(self, sql, args=()):
        with self._lock:
            return [dict(row) for row in self._db.execute(sql, args)]

    def _run(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args)

    def transaction(self):
        return _Transaction(self._lock, self._db)

    # -- wikis ---------------------------------------------------------------------------------

    def save_wiki(self, wiki):
        """Insert or refresh a page. Returns "new", "changed" or "same"."""
        wiki = dict(wiki, hash=hashlib.sha256(wiki["text"].encode()).hexdigest(), pulled_at=time.time())
        for name in WIKI_JSON:
            wiki[name] = json.dumps(wiki[name], ensure_ascii=False)
        with self._lock:
            old = self._all("SELECT hash FROM wikis WHERE id = ?", (wiki["id"],))
            columns = list(wiki)
            self._db.execute(
                f"INSERT OR REPLACE INTO wikis ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                [wiki[c] for c in columns])
        if not old:
            return "new"
        return "same" if old[0]["hash"] == wiki["hash"] else "changed"

    def wikis(self, ids=None):
        rows = self._all("SELECT * FROM wikis ORDER BY pulled_at, id")
        for row in rows:
            _load(row, WIKI_JSON)
        if ids is None:
            return rows
        by_id = {row["id"]: row for row in rows}
        return [by_id[i] for i in dict.fromkeys(ids) if i in by_id]

    def wiki_list(self, book_id=None):
        """Light rows for the library table, with each page's status in the given lorebook."""
        rows = self._all(
            "SELECT w.id, w.title, w.category, w.post_count, w.pulled_at, w.updated_at, length(w.text) AS chars, "
            "CASE WHEN b.wiki_id IS NULL THEN 'new' WHEN b.hash = w.hash THEN 'done' ELSE 'changed' END AS status "
            "FROM wikis w LEFT JOIN book_wikis b ON b.wiki_id = w.id AND b.book_id = ? "
            "ORDER BY w.pulled_at, w.id", (book_id,))
        return rows

    def wiki_named(self, title):
        """A remembered page by title, or by a name that is known to lead to it."""
        rows = self._all("SELECT id FROM wikis WHERE title = ?", (title,)) or self._all(
            "SELECT id FROM wikis WHERE EXISTS (SELECT 1 FROM json_each(aliases) WHERE value = ?) LIMIT 1", (title,))
        return self.wikis([rows[0]["id"]])[0] if rows else None

    def delete_wikis(self, ids):
        with self.transaction():
            for i in ids:
                self._run("DELETE FROM wikis WHERE id = ?", (i,))
                self._run("DELETE FROM book_wikis WHERE wiki_id = ?", (i,))

    # -- lorebooks -----------------------------------------------------------------------------

    def books(self):
        return self._all("SELECT b.id, b.name, (SELECT count(*) FROM entries WHERE book_id = b.id) AS entries "
                         "FROM books b ORDER BY b.created_at")

    def book(self, book_id):
        rows = self._all("SELECT * FROM books WHERE id = ?", (book_id,))
        if not rows:
            raise ValueError("That lorebook does not exist any more.")
        return rows[0]

    def add_book(self, name):
        return self._named(name, "INSERT INTO books (name, created_at) VALUES (?, ?)", (time.time(),)).lastrowid

    def rename_book(self, book_id, name):
        self._named(name, "UPDATE books SET name = ? WHERE id = ?", (book_id,))

    def _named(self, name, sql, args):
        name = (name or "").strip()
        if not name:
            raise ValueError("Give the lorebook a name.")
        try:
            return self._run(sql, (name, *args))
        except sqlite3.IntegrityError:
            raise ValueError(f"You already have a lorebook called {name}.") from None

    def delete_book(self, book_id):
        self._run("DELETE FROM books WHERE id = ?", (book_id,))

    def mark_built(self, book_id, wiki):
        self._run("INSERT OR REPLACE INTO book_wikis VALUES (?, ?, ?)", (book_id, wiki["id"], wiki["hash"]))

    def forget_built(self, book_id, wiki_ids):
        for wiki_id in wiki_ids:
            self._run("DELETE FROM book_wikis WHERE book_id = ? AND wiki_id = ?", (book_id, wiki_id))

    # -- entries -------------------------------------------------------------------------------

    def entries(self, book_id):
        rows = self._all("SELECT * FROM entries WHERE book_id = ? ORDER BY id", (book_id,))
        for row in rows:
            _load(row, ENTRY_JSON)
            row["enabled"], row["edited"] = bool(row["enabled"]), bool(row["edited"])
        return rows

    def entry(self, entry_id):
        rows = self._all("SELECT book_id FROM entries WHERE id = ?", (entry_id,))
        for row in self.entries(rows[0]["book_id"]) if rows else []:
            if row["id"] == entry_id:
                return row
        raise ValueError("That entry does not exist any more.")

    def add_entry(self, book_id, entry):
        row = {"title": "", "keys": [], "secondary": [], "content": "", "ord": 100, "enabled": True,
               "edited": False, "sources": [], "flags": [], "merged": []}
        row.update({k: v for k, v in entry.items() if k in row})
        for name in ENTRY_JSON:
            row[name] = json.dumps(row[name], ensure_ascii=False)
        return self._run(
            f"INSERT INTO entries (book_id, {', '.join(row)}) VALUES (?{', ?' * len(row)})",
            (book_id, *row.values())).lastrowid

    def update_entry(self, entry_id, changes):
        allowed = {"title", "keys", "secondary", "content", "ord", "enabled", "edited", "sources", "flags", "merged"}
        changes = {k: v for k, v in changes.items() if k in allowed}
        for name in ENTRY_JSON:
            if name in changes:
                changes[name] = json.dumps(changes[name], ensure_ascii=False)
        if changes:
            self._run(f"UPDATE entries SET {', '.join(f'{k} = ?' for k in changes)} WHERE id = ?",
                      (*changes.values(), entry_id))

    def delete_entry(self, entry_id):
        self._run("DELETE FROM entries WHERE id = ?", (entry_id,))

    # -- AI answers ----------------------------------------------------------------------------

    def answer(self, key):
        rows = self._all("SELECT response FROM answers WHERE key = ?", (key,))
        return rows[0]["response"] if rows else None

    def save_answer(self, key, response):
        self._run("INSERT OR REPLACE INTO answers VALUES (?, ?, ?)", (key, response, time.time()))


class _Transaction:
    def __init__(self, lock, db):
        self._lock, self._db = lock, db

    def __enter__(self):
        self._lock.acquire()
        try:
            self._db.execute("BEGIN")
        except BaseException:
            self._lock.release()
            raise

    def __exit__(self, kind, value, traceback):
        try:
            self._db.execute("ROLLBACK" if kind else "COMMIT")
        finally:
            self._lock.release()


def _load(row, names):
    for name in names:
        row[name] = json.loads(row[name])
