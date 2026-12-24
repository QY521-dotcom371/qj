from __future__ import annotations

import array
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .chunk import Chunk

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    collection TEXT NOT NULL DEFAULT 'default',
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    mtime REAL,
    size INTEGER,
    pages INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source, collection)
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL,
    text TEXT NOT NULL,
    tokens INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    page INTEGER,
    t_start REAL,
    t_end REAL
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text,
    heading,
    tokenize='trigram'
);
CREATE TABLE IF NOT EXISTS vectors (
    chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vec BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '',
    collection TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    meta_json TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_docs_collection ON docs(collection);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
"""

_UNSET = object()

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u3400-\u4dbf\u4e00-\u9fff]+")
# Optional structural particle: users often add/remove "的" without changing
# intent, but it changes every overlapping trigram. FTS also searches the
# particle-stripped variant, while the vector query keeps the original text.
_FTS_PARTICLE_RE = re.compile(
    r"(?<=[\u3400-\u4dbf\u4e00-\u9fff])的(?=[\u3400-\u4dbf\u4e00-\u9fff])"
)

# Common question words and filler phrases. They are stripped before n-grams
# are built: otherwise a trigram such as "是什么" matches nearly every chunk
# and defeats the low-confidence gate.
_QUESTION_STOP_PHRASES = (
    "什么时候",
    "是什么",
    "是多少",
    "为什么",
    "怎么样",
    "哪一个",
    "哪一种",
    "有没有",
    "哪个",
    "哪些",
    "哪种",
    "怎么",
    "如何",
    "是否",
    "请问",
    "大约",
    "大概",
    "什么",
    "多少",
    "是谁",
    "这个",
    "那个",
    "里面",
    "其中",
    "一下",
)


class Store:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.qj_dir = workspace / ".qj"
        self.qj_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.qj_dir / "qj.db"
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        with self.conn:
            columns = {row[1] for row in self.conn.execute("PRAGMA table_info(chunks)")}
            if "t_start" not in columns:
                self.conn.execute("ALTER TABLE chunks ADD COLUMN t_start REAL")
            if "t_end" not in columns:
                self.conn.execute("ALTER TABLE chunks ADD COLUMN t_end REAL")
            self.conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', '1')"
            )

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ docs

    def get_doc(self, source: str, collection: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM docs WHERE source = ? AND collection = ?",
            (source, collection),
        ).fetchone()

    def get_doc_by_id(self, doc_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM docs WHERE id = ?", (doc_id,)
        ).fetchone()

    def list_chunks(self, doc_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT id, doc_id, ord, text, tokens, heading, page, t_start, t_end "
            "FROM chunks WHERE doc_id = ? ORDER BY ord",
            (doc_id,),
        ).fetchall()

    def get_chunk(self, chunk_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT c.*, d.source AS source, d.title AS title, d.kind AS kind, d.collection AS collection "
            "FROM chunks c JOIN docs d ON d.id = c.doc_id WHERE c.id = ?",
            (chunk_id,),
        ).fetchone()

    def list_docs(self, collection: str | None = None) -> list[sqlite3.Row]:
        sql = (
            "SELECT d.*, (SELECT COUNT(*) FROM chunks c WHERE c.doc_id = d.id) AS chunk_count "
            "FROM docs d "
        )
        params: list[Any] = []
        if collection:
            sql += "WHERE d.collection = ? "
            params.append(collection)
        sql += "ORDER BY d.id"
        return self.conn.execute(sql, params).fetchall()

    def _delete_doc_chunks(self, doc_id: int) -> None:
        chunk_ids = [
            row["id"]
            for row in self.conn.execute(
                "SELECT id FROM chunks WHERE doc_id = ?", (doc_id,)
            ).fetchall()
        ]
        for chunk_id in chunk_ids:
            self.conn.execute("DELETE FROM chunks_fts WHERE rowid = ?", (chunk_id,))
        self.conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))

    def _delete_doc_rows(self, doc_id: int) -> None:
        self._delete_doc_chunks(doc_id)
        self.conn.execute("DELETE FROM docs WHERE id = ?", (doc_id,))

    def delete_doc(self, doc_id: int) -> None:
        with self.conn:
            self._delete_doc_rows(doc_id)

    def update_doc_file_meta(
        self, doc_id: int, mtime: float | None, size: int | None
    ) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE docs SET mtime = ?, size = ? WHERE id = ?",
                (mtime, size, doc_id),
            )

    def replace_document(
        self,
        *,
        source: str,
        collection: str,
        kind: str,
        title: str,
        content_sha256: str,
        mtime: float | None,
        size: int | None,
        pages: int | None,
        chunks: list[Chunk],
        vectors: list[list[float]] | None = None,
        model: str | None = None,
    ) -> int:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.conn:
            existing = self.conn.execute(
                "SELECT id FROM docs WHERE source = ? AND collection = ?",
                (source, collection),
            ).fetchone()
            if existing:
                doc_id = int(existing["id"])
                self._delete_doc_chunks(doc_id)
                self.conn.execute(
                    "UPDATE docs SET kind = ?, title = ?, content_sha256 = ?, mtime = ?, size = ?, pages = ?, updated_at = ? "
                    "WHERE id = ?",
                    (kind, title, content_sha256, mtime, size, pages, now, doc_id),
                )
            else:
                cursor = self.conn.execute(
                    "INSERT INTO docs(source, collection, kind, title, content_sha256, mtime, size, pages, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        source,
                        collection,
                        kind,
                        title,
                        content_sha256,
                        mtime,
                        size,
                        pages,
                        now,
                        now,
                    ),
                )
                doc_id = int(cursor.lastrowid)
            for index, chunk in enumerate(chunks):
                cursor = self.conn.execute(
                    "INSERT INTO chunks(doc_id, ord, text, tokens, heading, page, t_start, t_end) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        doc_id,
                        index,
                        chunk.text,
                        chunk.tokens,
                        chunk.heading or "",
                        chunk.page,
                        chunk.t_start,
                        chunk.t_end,
                    ),
                )
                chunk_id = int(cursor.lastrowid)
                self.conn.execute(
                    "INSERT INTO chunks_fts(rowid, text, heading) VALUES (?, ?, ?)",
                    (chunk_id, chunk.text, chunk.heading or ""),
                )
                if vectors is not None and model and index < len(vectors):
                    vec = vectors[index]
                    self.conn.execute(
                        "INSERT INTO vectors(chunk_id, model, dim, vec) VALUES (?, ?, ?, ?)",
                        (chunk_id, model, len(vec), array.array("f", vec).tobytes()),
                    )
            return doc_id

    # ----------------------------------------------------------------- stats

    def stats(self) -> dict[str, Any]:
        docs = self.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        chunks = self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        vectors = self.conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
        collections = [
            row[0]
            for row in self.conn.execute(
                "SELECT DISTINCT collection FROM docs ORDER BY collection"
            ).fetchall()
        ]
        updated_at = self.conn.execute("SELECT MAX(updated_at) FROM docs").fetchone()[0]
        return {
            "docs": docs,
            "chunks": chunks,
            "vectors": vectors,
            "collections": collections,
            "updated_at": updated_at,
        }

    # -------------------------------------------------------------- sessions

    @staticmethod
    def _iso_now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def create_session(
        self, *, title: str = "", collection: str | None = None
    ) -> int:
        now = self._iso_now()
        with self.conn:
            cursor = self.conn.execute(
                "INSERT INTO sessions(title, collection, created_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (title, collection or None, now, now),
            )
            return int(cursor.lastrowid)

    def list_sessions(
        self, limit: int = 100, query: str = ""
    ) -> list[dict[str, Any]]:
        limit = max(1, min(200, int(limit)))
        q = str(query or "").strip()
        if q:
            rows = self.conn.execute(
                "SELECT s.id, s.title, s.collection, s.created_at, s.updated_at, "
                "(SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count, "
                "(SELECT substr(m.content, 1, 180) FROM messages m "
                " WHERE m.session_id = s.id AND instr(lower(m.content), lower(?)) > 0 "
                " ORDER BY m.id DESC LIMIT 1) AS match_snippet "
                "FROM sessions s "
                "WHERE instr(lower(s.title), lower(?)) > 0 "
                "OR EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.id "
                "AND instr(lower(m.content), lower(?)) > 0) "
                "ORDER BY s.updated_at DESC, s.id DESC LIMIT ?",
                (q, q, q, limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT s.id, s.title, s.collection, s.created_at, s.updated_at, "
                "(SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count, "
                "NULL AS match_snippet "
                "FROM sessions s ORDER BY s.updated_at DESC, s.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_session(self, session_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT s.id, s.title, s.collection, s.created_at, s.updated_at, "
            "(SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count "
            "FROM sessions s WHERE s.id = ?",
            (int(session_id),),
        ).fetchone()
        return dict(row) if row else None

    def update_session(
        self,
        session_id: int,
        *,
        title: str | None = None,
        collection: Any = _UNSET,
    ) -> bool:
        fields: list[str] = []
        params: list[Any] = []
        if title is not None:
            fields.append("title = ?")
            params.append(title)
        if collection is not _UNSET:
            fields.append("collection = ?")
            params.append(collection or None)
        if not fields:
            return self.get_session(session_id) is not None
        fields.append("updated_at = ?")
        params.append(self._iso_now())
        params.append(int(session_id))
        with self.conn:
            cursor = self.conn.execute(
                f"UPDATE sessions SET {', '.join(fields)} WHERE id = ?", params
            )
        return cursor.rowcount > 0

    def delete_session(self, session_id: int) -> bool:
        with self.conn:
            cursor = self.conn.execute(
                "DELETE FROM sessions WHERE id = ?", (int(session_id),)
            )
        return cursor.rowcount > 0

    def list_messages(self, session_id: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT id, session_id, role, content, meta_json, created_at "
            "FROM messages WHERE session_id = ? ORDER BY id",
            (int(session_id),),
        ).fetchall()
        messages: list[dict[str, Any]] = []
        for row in rows:
            meta = None
            if row["meta_json"]:
                try:
                    meta = json.loads(row["meta_json"])
                except Exception:
                    meta = None
            messages.append(
                {
                    "id": row["id"],
                    "session_id": row["session_id"],
                    "role": row["role"],
                    "content": row["content"],
                    "meta": meta,
                    "created_at": row["created_at"],
                }
            )
        return messages

    def append_message(
        self,
        session_id: int,
        role: str,
        content: str,
        meta: dict[str, Any] | None = None,
    ) -> int:
        now = self._iso_now()
        meta_json = json.dumps(meta, ensure_ascii=False) if meta is not None else None
        with self.conn:
            cursor = self.conn.execute(
                "INSERT INTO messages(session_id, role, content, meta_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (int(session_id), role, content, meta_json, now),
            )
            if role == "user":
                row = self.conn.execute(
                    "SELECT title FROM sessions WHERE id = ?", (int(session_id),)
                ).fetchone()
                if row is not None and not (row["title"] or "").strip():
                    title = re.sub(r"\s+", " ", content).strip()
                    if len(title) > 30:
                        title = title[:30] + "…"
                    if title:
                        self.conn.execute(
                            "UPDATE sessions SET title = ? WHERE id = ?",
                            (title, int(session_id)),
                        )
            self.conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (now, int(session_id)),
            )
            return int(cursor.lastrowid)

    def count_vectors(self, model: str | None = None) -> int:
        if model is None:
            return self.conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
        return self.conn.execute(
            "SELECT COUNT(*) FROM vectors WHERE model = ?", (model,)
        ).fetchone()[0]

    def chunks_without_vectors(
        self, model: str, collection: str | None = None
    ) -> list[sqlite3.Row]:
        sql = (
            "SELECT c.id AS id, c.text AS text, c.heading AS heading, c.page AS page, d.title AS title "
            "FROM chunks c JOIN docs d ON d.id = c.doc_id "
            "LEFT JOIN vectors v ON v.chunk_id = c.id AND v.model = ? "
            "WHERE v.chunk_id IS NULL"
        )
        params: list[Any] = [model]
        if collection:
            sql += " AND d.collection = ?"
            params.append(collection)
        sql += " ORDER BY c.id"
        return self.conn.execute(sql, params).fetchall()

    def set_vector(self, chunk_id: int, model: str, vec: list[float]) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO vectors(chunk_id, model, dim, vec) VALUES (?, ?, ?, ?)",
                (chunk_id, model, len(vec), array.array("f", vec).tobytes()),
            )

    # ---------------------------------------------------------------- search

    @staticmethod
    def _row_to_hit(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "chunk_id": row["chunk_id"],
            "doc_id": row["doc_id"],
            "text": row["text"],
            "heading": row["heading"] or "",
            "page": row["page"],
            "t_start": row["t_start"],
            "t_end": row["t_end"],
            "source": row["source"],
            "title": row["title"],
            "kind": row["kind"],
        }

    @staticmethod
    def _clean_query(query: str) -> str:
        cleaned = query
        for phrase in _QUESTION_STOP_PHRASES:
            cleaned = cleaned.replace(phrase, " ")
        return cleaned

    def _fts_expression(self, query: str) -> str:
        cleaned = self._clean_query(query)
        variants = [cleaned]
        normalized = _FTS_PARTICLE_RE.sub("", cleaned)
        if normalized != cleaned:
            variants.append(normalized)
        terms: list[str] = []
        for variant in variants:
            for segment in _TOKEN_RE.findall(variant):
                if re.fullmatch(r"[A-Za-z0-9_]+", segment):
                    if len(segment) >= 2:
                        terms.append(segment)
                elif len(segment) <= 3:
                    if len(segment) >= 3:
                        terms.append(segment)
                else:
                    for i in range(len(segment) - 2):
                        terms.append(segment[i : i + 3])
        seen: set[str] = set()
        unique: list[str] = []
        for term in terms:
            key = term.lower()
            if key not in seen:
                seen.add(key)
                unique.append(term)
        unique = unique[:24]
        return " OR ".join('"' + term.replace('"', '""') + '"' for term in unique)

    def fts_search(
        self,
        query: str,
        collection: str | None = None,
        limit: int = 30,
        doc_id: int | None = None,
    ) -> list[dict[str, Any]]:
        expression = self._fts_expression(query)
        terms = [term.lower() for term in re.findall(r'"([^"]+)"', expression)]
        rows: list[sqlite3.Row] = []
        if expression:
            sql = """
                SELECT c.id AS chunk_id, c.doc_id AS doc_id, c.text AS text,
                       c.heading AS heading, c.page AS page,
                       c.t_start AS t_start, c.t_end AS t_end,
                       d.source AS source, d.title AS title, d.kind AS kind
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.rowid
                JOIN docs d ON d.id = c.doc_id
                WHERE chunks_fts MATCH ?
                  AND (? IS NULL OR d.collection = ?)
                  AND (? IS NULL OR c.doc_id = ?)
                ORDER BY bm25(chunks_fts)
                LIMIT ?
            """
            try:
                rows = self.conn.execute(
                    sql, (expression, collection, collection, doc_id, doc_id, limit)
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
        if rows:
            results: list[dict[str, Any]] = []
            for row in rows:
                hit = self._row_to_hit(row)
                haystack = (
                    (row["text"] or "") + " " + (row["heading"] or "")
                ).lower()
                hit["fts_method"] = "trigram"
                hit["fts_terms_total"] = len(terms)
                hit["fts_terms_hit"] = sum(1 for term in terms if term in haystack)
                results.append(hit)
            return results

        # Fallback only for short keyword-like queries: whole-term substring.
        # A bigram-OR fallback matched unrelated chunks through common words
        # ("视频", "多少", "是什么") and defeated abstention.
        compact = re.sub(r"\s+", "", self._clean_query(query))
        compact = compact.strip("？?。.!！,，、；;：:")
        if len(compact) < 2 or len(compact) > 8 or len(query.strip()) < 2:
            return []
        like = f"%{compact}%"
        sql = (
            "SELECT c.id AS chunk_id, c.doc_id AS doc_id, c.text AS text, "
            "c.heading AS heading, c.page AS page, c.t_start AS t_start, c.t_end AS t_end, "
            "d.source AS source, d.title AS title, d.kind AS kind "
            "FROM chunks c JOIN docs d ON d.id = c.doc_id "
            "WHERE (c.text LIKE ? OR c.heading LIKE ?) AND (? IS NULL OR d.collection = ?) "
            "AND (? IS NULL OR c.doc_id = ?) "
            "LIMIT ?"
        )
        try:
            rows = self.conn.execute(
                sql, (like, like, collection, collection, doc_id, doc_id, limit)
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        results = []
        for row in rows:
            hit = self._row_to_hit(row)
            hit["fts_method"] = "like"
            hit["fts_terms_total"] = 1
            hit["fts_terms_hit"] = 1
            results.append(hit)
        return results

    def vector_search(
        self,
        query_vec: list[float],
        model: str,
        collection: str | None = None,
        limit: int = 30,
        doc_id: int | None = None,
    ) -> list[dict[str, Any]]:
        import numpy as np

        rows = self.conn.execute(
            """
            SELECT c.id AS chunk_id, c.doc_id AS doc_id, c.text AS text,
                   c.heading AS heading, c.page AS page,
                   c.t_start AS t_start, c.t_end AS t_end,
                   d.source AS source, d.title AS title, d.kind AS kind,
                   v.vec AS vec
            FROM vectors v
            JOIN chunks c ON c.id = v.chunk_id
            JOIN docs d ON d.id = c.doc_id
            WHERE v.model = ? AND (? IS NULL OR d.collection = ?)
              AND (? IS NULL OR c.doc_id = ?)
            """,
            (model, collection, collection, doc_id, doc_id),
        ).fetchall()
        if not rows:
            return []
        q = np.asarray(query_vec, dtype="float32")
        norm = float(np.linalg.norm(q))
        if norm > 0:
            q = q / norm
        scored: list[tuple[float, sqlite3.Row]] = []
        for row in rows:
            vec = np.frombuffer(row["vec"], dtype="float32")
            scored.append((float(vec @ q), row))
        scored.sort(key=lambda pair: -pair[0])
        results: list[dict[str, Any]] = []
        for score, row in scored[:limit]:
            hit = self._row_to_hit(row)
            hit["vector_score"] = float(score)
            results.append(hit)
        return results
