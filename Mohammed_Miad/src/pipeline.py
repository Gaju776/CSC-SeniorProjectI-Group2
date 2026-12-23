"""Smallest working path for Problem A09: source-version traceability.

Four steps (collect, clean, extract, index) plus search, all recording
provenance in one SQLite file. Standard library only.

Simulated parts (see DESIGN.md Section 9):
  - Airflow is replaced by run_pipeline(), which runs the steps in order
    and retries a failed step once, the way an Airflow task retry would.
  - The language model is replaced by stub_model(), a deterministic
    extractor that returns the same typed fields the real model would.
  - The fixture is synthetic text standing in for saved Wikipedia/eCFR
    revisions.
"""
import hashlib
import json
import re
import sqlite3
import time
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS document_version (
    doc_id TEXT NOT NULL, source TEXT NOT NULL, source_url TEXT NOT NULL,
    version_id TEXT NOT NULL, content_hash TEXT NOT NULL,
    collected_at TEXT NOT NULL, raw_text TEXT NOT NULL,
    UNIQUE (doc_id, version_id)                                   -- R1
);
CREATE TABLE IF NOT EXISTS cleaned_text (
    text_identity TEXT PRIMARY KEY,                               -- R2
    doc_id TEXT NOT NULL, version_id TEXT NOT NULL,
    cleaning_version TEXT NOT NULL, text TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending','complete','failed')),
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_output (
    output_identity TEXT PRIMARY KEY,                             -- R3
    text_identity TEXT NOT NULL REFERENCES cleaned_text(text_identity),  -- R5
    model TEXT NOT NULL, prompt_version TEXT NOT NULL, prompt_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','complete','failed')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),  -- R8
    fields TEXT, failure_reason TEXT,
    started_at TEXT NOT NULL, completed_at TEXT,
    CHECK ((status = 'complete') = (fields IS NOT NULL))         -- R6
);
CREATE TABLE IF NOT EXISTS index_entry (
    doc_id TEXT PRIMARY KEY,                                      -- R10
    text_identity TEXT NOT NULL, output_identity TEXT, indexed_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(doc_id UNINDEXED, body);
CREATE TABLE IF NOT EXISTS run_log (
    run_id TEXT PRIMARY KEY, configuration TEXT NOT NULL,
    started_at TEXT NOT NULL, finished_at TEXT, outcome TEXT
);
"""

BASELINE_SCHEMA = """
CREATE TABLE IF NOT EXISTS baseline_doc (doc_id TEXT PRIMARY KEY, raw_text TEXT, text TEXT, fields TEXT);
CREATE TABLE IF NOT EXISTS baseline_run (run_id TEXT PRIMARY KEY, cleaning_version TEXT,
    model TEXT, prompt_version TEXT, started_at TEXT, finished_at TEXT, outcome TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS baseline_fts USING fts5(doc_id UNINDEXED, body);
"""

PROMPT_TEXT = {"extract-v1": "Extract topic, effective dates, and organizations as JSON."}


class InjectedCrash(Exception):
    """Raised by the failure injector to stand in for a worker crash."""


class ModelTimeout(Exception):
    """Raised to stand in for a model call that does not answer in time."""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def connect(path):
    conn = sqlite3.connect(path, isolation_level=None)   # autocommit: each statement is its own step
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


# ---------------------------------------------------------------- collect
def collect(conn, fixture):
    """Register document versions not seen before (F1). Never edits old ones."""
    added = 0
    for d in fixture:
        cur = conn.execute(
            "INSERT OR IGNORE INTO document_version VALUES (?,?,?,?,?,?,?)",
            (d["doc_id"], d["source"], d["source_url"], d["version_id"],
             sha(d["raw_text"]), now(), d["raw_text"]))
        added += cur.rowcount
    return added


# ---------------------------------------------------------------- clean
def clean_text(raw):
    text = re.sub(r"<[^>]+>", " ", raw)          # strip tags
    return re.sub(r"\s+", " ", text).strip()


def clean(conn, versions, cleaning_version, stop_after=None):
    """Clean each version under its identity. Skips identities already complete (C1).

    stop_after: failure injector. After saving that many NEW records in this
    call, raise InjectedCrash before the step reports success.
    """
    saved_this_call = 0
    for doc_id, version_id in versions:
        tid = f"{doc_id}/{version_id}/{cleaning_version}"
        conn.execute("INSERT OR IGNORE INTO cleaned_text VALUES (?,?,?,?,NULL,'pending',?)",
                     (tid, doc_id, version_id, cleaning_version, now()))
        status = conn.execute("SELECT status FROM cleaned_text WHERE text_identity=?", (tid,)).fetchone()[0]
        if status == "complete":
            continue                              # already complete: skip, no rework
        raw, stored_hash = conn.execute(
            "SELECT raw_text, content_hash FROM document_version WHERE doc_id=? AND version_id=?",
            (doc_id, version_id)).fetchone()
        if sha(raw) != stored_hash:               # misuse M3: fixture edited after collection
            conn.execute("UPDATE cleaned_text SET status='failed', updated_at=? WHERE text_identity=?",
                         (now(), tid))
            continue
        conn.execute("UPDATE cleaned_text SET text=?, status='complete', updated_at=? "
                     "WHERE text_identity=? AND status='pending'", (clean_text(raw), now(), tid))
        saved_this_call += 1
        if stop_after is not None and saved_this_call >= stop_after:
            raise InjectedCrash(f"injected crash after saving {saved_this_call} items")


# ---------------------------------------------------------------- extract
def stub_model(text, timeout_flag=False):
    """Stand-in for the language model: deterministic, typed output."""
    if timeout_flag:
        raise ModelTimeout("model did not answer in time")
    dates = re.findall(r"\b(20\d\d-\d\d-\d\d)\b", text)
    orgs = re.findall(r"\b(Agency [A-Z])\b", text)
    topic = text.split(".")[0][:60]
    return {"topic": topic, "effective_dates": dates, "organizations": sorted(set(orgs))}


def valid(fields):
    return (isinstance(fields.get("topic"), str) and isinstance(fields.get("effective_dates"), list)
            and all(re.fullmatch(r"20\d\d-\d\d-\d\d", d) for d in fields["effective_dates"])
            and isinstance(fields.get("organizations"), list))


def extract_fields(conn, doc_id, version_id, settings, timeouts=None):
    """Section 7.1 EXTRACT_FIELDS. Returns an outcome string.

    timeouts: set of output identities whose NEXT model call should time out
    (failure injector for test T3). An identity is removed once used.
    """
    timeouts = timeouts if timeouts is not None else set()
    tid = f"{doc_id}/{version_id}/{settings['cleaning_version']}"
    row = conn.execute("SELECT status, text FROM cleaned_text WHERE text_identity=?", (tid,)).fetchone()
    if row is None or row[0] != "complete":
        return "MISSING_INPUT"
    oid = f"{tid}/{settings['model']}/{settings['prompt_version']}"
    phash = sha(PROMPT_TEXT[settings["prompt_version"]])
    conn.execute("INSERT OR IGNORE INTO ai_output (output_identity, text_identity, model, prompt_version, "
                 "prompt_hash, status, attempts, started_at) VALUES (?,?,?,?,?,'pending',0,?)",
                 (oid, tid, settings["model"], settings["prompt_version"], phash, now()))
    status, attempts, stored_hash = conn.execute(
        "SELECT status, attempts, prompt_hash FROM ai_output WHERE output_identity=?", (oid,)).fetchone()
    if status == "complete":
        return "ALREADY_COMPLETE"
    if status == "failed":
        return "FAILED"
    if stored_hash != phash:
        return "PROMPT_MISMATCH"
    last_reason = None
    while attempts < 3:
        conn.execute("UPDATE ai_output SET attempts = attempts + 1 WHERE output_identity=? AND status='pending'", (oid,))
        attempts += 1
        try:
            fields = stub_model(row[1], timeout_flag=(oid in timeouts))
        except ModelTimeout as e:
            timeouts.discard(oid)
            last_reason = str(e)
            continue                              # waits of 10 s / 20 s skipped in the stand-in
        if not valid(fields):
            last_reason = "fields failed the type check"
            continue
        changed = conn.execute("UPDATE ai_output SET status='complete', fields=?, completed_at=? "
                               "WHERE output_identity=? AND status='pending'",
                               (json.dumps(fields), now(), oid)).rowcount
        return "COMPLETE" if changed == 1 else "ALREADY_COMPLETE"
    conn.execute("UPDATE ai_output SET status='failed', failure_reason=? WHERE output_identity=? AND status='pending'",
                 (last_reason, oid))
    return "FAILED"


# ---------------------------------------------------------------- index and search
def index(conn, settings):
    """One current entry per document (R10): newest version, active model and prompt."""
    conn.execute("DELETE FROM search_fts")
    docs = conn.execute("SELECT DISTINCT doc_id FROM document_version").fetchall()
    for (doc_id,) in docs:
        newest = conn.execute("SELECT version_id FROM document_version WHERE doc_id=? "
                              "ORDER BY collected_at DESC, version_id DESC LIMIT 1", (doc_id,)).fetchone()[0]
        tid = f"{doc_id}/{newest}/{settings['cleaning_version']}"
        t = conn.execute("SELECT text FROM cleaned_text WHERE text_identity=? AND status='complete'", (tid,)).fetchone()
        if t is None:
            continue
        oid = f"{tid}/{settings['model']}/{settings['prompt_version']}"
        o = conn.execute("SELECT 1 FROM ai_output WHERE output_identity=? AND status='complete'", (oid,)).fetchone()
        conn.execute("INSERT OR REPLACE INTO index_entry VALUES (?,?,?,?)",
                     (doc_id, tid, oid if o else None, now()))
        conn.execute("INSERT INTO search_fts VALUES (?,?)", (doc_id, t[0]))


def search(conn, query):
    """Return matching documents with their full provenance (F4)."""
    out = []
    for (doc_id,) in conn.execute("SELECT doc_id FROM search_fts WHERE search_fts MATCH ?", (query,)):
        tid, oid = conn.execute("SELECT text_identity, output_identity FROM index_entry WHERE doc_id=?",
                                (doc_id,)).fetchone()
        d_id, ver, cv = tid.split("/")
        src, url, h, coll = conn.execute("SELECT source, source_url, content_hash, collected_at FROM document_version "
                                         "WHERE doc_id=? AND version_id=?", (d_id, ver)).fetchone()
        result = {"document_id": d_id, "source": src, "source_url": url, "document_version": ver,
                  "content_hash": h, "collected_at": coll, "text_identity": tid, "fields_identity": oid}
        if oid:
            result["fields"] = json.loads(conn.execute("SELECT fields FROM ai_output WHERE output_identity=?",
                                                       (oid,)).fetchone()[0])
        out.append(result)
    return out


# ---------------------------------------------------------------- runners
def run_pipeline(conn, fixture, settings, run_id, stop_after=None, timeouts=None, log=print):
    """Stand-in for one Airflow DAG run: steps in order, each step retried once on failure."""
    conn.execute("INSERT INTO run_log VALUES (?,?,?,NULL,NULL)", (run_id, "per-output", now()))
    versions = [(d["doc_id"], d["version_id"]) for d in fixture]
    outcomes = {}

    def step(name, fn):
        for attempt in (1, 2):
            try:
                return fn(attempt)
            except InjectedCrash as e:
                log(f"[{run_id}] task {name} attempt {attempt} FAILED: {e}")
                if attempt == 2:
                    raise
                log(f"[{run_id}] task {name}: retrying (Airflow-style task retry)")

    step("collect", lambda a: collect(conn, fixture))
    step("clean", lambda a: clean(conn, versions, settings["cleaning_version"],
                                  stop_after=stop_after if a == 1 else None))

    def do_extract(a):
        for doc_id, ver in versions:
            o = extract_fields(conn, doc_id, ver, settings, timeouts)
            outcomes[o] = outcomes.get(o, 0) + 1
    step("extract", do_extract)
    step("index", lambda a: index(conn, settings))
    conn.execute("UPDATE run_log SET finished_at=?, outcome='success' WHERE run_id=?", (now(), run_id))
    return outcomes


def run_baseline(conn, fixture, settings, run_id):
    """Configuration A: one record per run, stored copies overwritten, no per-output records."""
    conn.executescript(BASELINE_SCHEMA)
    started = now()
    conn.execute("DELETE FROM baseline_fts")
    for d in fixture:
        text = clean_text(d["raw_text"])
        fields = stub_model(text)
        conn.execute("INSERT OR REPLACE INTO baseline_doc VALUES (?,?,?,?)",
                     (d["doc_id"], d["raw_text"], text, json.dumps(fields)))
        conn.execute("INSERT INTO baseline_fts VALUES (?,?)", (d["doc_id"], text))
    conn.execute("INSERT INTO baseline_run VALUES (?,?,?,?,?,?,?)",
                 (run_id, settings["cleaning_version"], settings["model"], settings["prompt_version"],
                  started, now(), "success"))


def make_fixture(n=100, revision="rev-1001"):
    """Synthetic stand-in for saved Wikipedia and eCFR revisions."""
    docs = []
    for i in range(1, n + 1):
        src = "wikipedia" if i % 2 else "ecfr"
        date = "2025-07-01" if revision == "rev-1001" else "2026-07-01"
        docs.append({
            "doc_id": f"D{i}", "source": src, "version_id": revision,
            "source_url": f"https://example.org/{src}/page-{i}",
            "raw_text": f"<p>Reporting requirements for program {i}.</p> "
                        f"<p>The rule takes effect on {date} and is administered by Agency {'ABC'[i % 3]}.</p>"})
    return docs
