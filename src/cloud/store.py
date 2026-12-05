"""Cloud-only SQLite store. A single worker owns its connection."""
from contextlib import contextmanager
from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3

DDL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, data_mode TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS records (
    run_id TEXT, kind TEXT, identity TEXT, seq INTEGER, payload TEXT NOT NULL,
    PRIMARY KEY (run_id, kind, identity)
);
CREATE INDEX IF NOT EXISTS records_order ON records(run_id, kind, seq);
CREATE TABLE IF NOT EXISTS controls (
    request_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, request TEXT NOT NULL, result TEXT
);
CREATE TABLE IF NOT EXISTS journal (
    run_id TEXT, seq INTEGER, PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS journal_progress (
    run_id TEXT PRIMARY KEY, through_seq INTEGER NOT NULL
);
"""

TABLE_VIEWS = {
    "runs": ("run_id, data_mode, created_at", "created_at DESC, run_id DESC"),
    "records": (
        """run_id, kind, seq,
        json_extract(payload, '$.sim_time_utc') AS sim_time_utc,
        json_extract(payload, '$.event_type') AS event_type,
        json_extract(payload, '$.site_power_kw') AS site_power_kw,
        json_extract(payload, '$.capacity_kw') AS capacity_kw,
        json_array_length(payload, '$.vehicles') AS vehicle_count""",
        "seq DESC, run_id DESC, kind, identity DESC",
    ),
    "controls": (
        """run_id, request_id, json_extract(request, '$.action') AS action,
        json_extract(request, '$.capacity_kw') AS capacity_kw,
        json_extract(request, '$.duration_sim_seconds') AS duration_sim_seconds,
        CASE json_extract(result, '$.accepted') WHEN 1 THEN 'confirmed'
            WHEN 0 THEN 'rejected' ELSE 'pending' END AS status,
        json_extract(result, '$.reason') AS reason""",
        "rowid DESC",
    ),
    "journal": ("run_id, seq", "seq DESC, run_id DESC"),
    "journal_progress": ("run_id, through_seq", "through_seq DESC, run_id DESC"),
}


def encode(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)


class Store:
    def __init__(self, path):
        self.path = Path(path)

    def open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(DDL)

    def close(self):
        self.db.close()

    @contextmanager
    def reader(self):
        reader = Store(self.path)
        reader.db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            reader.db.execute("BEGIN")
            yield reader
        finally:
            reader.close()

    def run(self, run_id):
        row = self.db.execute("SELECT data_mode FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return row[0] if row else None

    def latest_run(self):
        row = self.db.execute("SELECT run_id FROM runs ORDER BY created_at DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def table_page(self, table, *, run_id, kind, page, limit):
        columns, order = TABLE_VIEWS[table]
        filters, params = [], []
        if run_id is not None:
            filters.append("run_id = ?")
            params.append(run_id)
        if table == "records" and kind is not None:
            filters.append("kind = ?")
            params.append(kind)
        where = " WHERE " + " AND ".join(filters) if filters else ""
        count = self.db.execute(f"SELECT COUNT(*) FROM {table}{where}", params).fetchone()[0]
        page = min(page, max(1, (count + limit - 1) // limit))
        cursor = self.db.execute(f"SELECT {columns} FROM {table}{where} ORDER BY {order} LIMIT ? OFFSET ?",
                                 (*params, limit, (page - 1) * limit))
        names = [column[0] for column in cursor.description]
        return {"total": count, "page": page, "limit": limit, "columns": names,
                "rows": [dict(zip(names, row)) for row in cursor]}

    def put(self, kind, identity, seq, payload, data_mode):
        run_id = payload["run_id"]
        key = (run_id, kind, str(identity))
        serialized = encode(payload)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO runs VALUES (?, ?, ?)",
                            (run_id, data_mode, datetime.now(UTC).isoformat()))
            if self.run(run_id) != data_mode:
                raise ValueError("Run data mode changed")
            row = self.db.execute("SELECT payload FROM records WHERE run_id=? AND kind=? AND identity=?", key).fetchone()
            if row:
                if row[0] != serialized:
                    raise ValueError(f"Conflicting duplicate {kind}")
                return False
            self.db.execute("INSERT INTO records VALUES (?, ?, ?, ?, ?)", (*key, seq, serialized))
        return True

    def latest(self, run_id, kind):
        row = self.db.execute(
            "SELECT payload FROM records WHERE run_id=? AND kind=? ORDER BY seq DESC LIMIT 1", (run_id, kind)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def read(self, run_id, kind, *, limit=None):
        if limit is not None:
            recent = self.db.execute(
                "SELECT payload FROM records WHERE run_id=? AND kind=? ORDER BY seq DESC, identity DESC LIMIT ?",
                (run_id, kind, limit),
            ).fetchall()
            return [json.loads(row[0]) for row in reversed(recent)]
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT payload FROM records WHERE run_id=? AND kind=? ORDER BY seq, identity", (run_id, kind)
        )]

    def run_status(self, run_id):
        row = self.db.execute(
            """SELECT json_extract(payload, '$.event_type') AS event_type
               FROM records WHERE run_id=? AND kind='event'
               AND event_type IN ('started', 'paused', 'resumed', 'finished')
               ORDER BY seq DESC LIMIT 1""", (run_id,),
        ).fetchone()
        return row[0] if row else None

    def power_series(self, run_id):
        return [json.loads(row[0]) for row in self.db.execute(
            """SELECT json_object('run_id', run_id, 'execution_seq', seq,
                        'sim_time_utc', json_extract(payload, '$.sim_time_utc'),
                        'site_power_kw', json_extract(payload, '$.site_power_kw'),
                        'capacity_kw', json_extract(payload, '$.capacity_kw'),
                        'vehicles', json((SELECT json_group_array(json_object('session_id', json_extract(value, '$.session_id')))
                                          FROM json_each(payload, '$.vehicles'))))
               FROM records WHERE run_id=? AND kind='execution' ORDER BY seq, identity""", (run_id,),
        )]

    def command(self, run_id, snapshot_seq):
        row = self.db.execute("SELECT payload FROM records WHERE run_id=? AND kind='command' AND identity=?",
                              (run_id, str(snapshot_seq))).fetchone()
        return json.loads(row[0]) if row else None

    def control(self, request):
        saved = self.control_request(request["request_id"])
        if saved is not None:
            payload, result = saved
            if payload != request:
                raise ValueError("request_id already used for another operation")
            return result
        with self.db:
            self.db.execute("INSERT INTO controls VALUES (?, ?, ?, NULL)",
                            (request["request_id"], request["run_id"], encode(request)))
        return None

    def control_request(self, request_id):
        row = self.db.execute("SELECT request, result FROM controls WHERE request_id=?", (request_id,)).fetchone()
        if row:
            return json.loads(row[0]), json.loads(row[1]) if row[1] else None
        return None

    def confirm(self, result):
        with self.db:
            self.db.execute("UPDATE controls SET result=? WHERE request_id=? AND run_id=? AND result IS NULL",
                            (encode(result), result["request_id"], result["run_id"]))

    def progress(self, run_id):
        row = self.db.execute("SELECT through_seq FROM journal_progress WHERE run_id=?", (run_id,)).fetchone()
        return row[0] if row else 0

    def journal_status(self, run_id):
        """没有连续同步证据时，云端不能把缺失结算的累计电量标为精确。"""
        row = self.db.execute("SELECT MAX(seq) FROM journal WHERE run_id=?", (run_id,)).fetchone()
        latest = (row[0] if row else None) or 0
        through = self.progress(run_id)
        return {"through_seq": through, "latest_received_seq": latest,
                "complete": latest > 0 and through == latest}

    def journal_record(self, run_id, seq):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO journal VALUES (?, ?)", (run_id, seq))
            through = self.progress(run_id)
            if seq == through + 1:
                for (value,) in self.db.execute("SELECT seq FROM journal WHERE run_id=? AND seq>? ORDER BY seq",
                                                (run_id, through)):
                    if value != through + 1:
                        break
                    through = value
                self.db.execute("INSERT OR REPLACE INTO journal_progress VALUES (?, ?)", (run_id, through))
        return through
