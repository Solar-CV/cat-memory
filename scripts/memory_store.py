#!/usr/bin/env python3
"""Local SQLite + FTS5 long-term memory store with bilingual (CJK/EN) search
and automatic human-readable memories.md mirroring.

Compatible with macOS system Python 3.9+ (standard library only).
"""

from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

VALID_CATEGORIES = ("profile", "preference", "project", "decision", "fact", "note")

CATEGORY_LABELS = {
    "profile": "👤 个人画像 (profile)",
    "preference": "⚙️ 偏好习惯 (preference)",
    "project": "📁 项目背景 (project)",
    "decision": "🧭 重要决策 (decision)",
    "fact": "📚 事实信息 (fact)",
    "note": "📝 其他笔记 (note)",
}

# Pure Chinese particles / pronouns used as chunk split delimiters during query extraction.
# Deliberately excludes characters that frequently appear inside real nouns (e.g. 能/会/为/对/说/下/一).
CJK_STOP_CHARS = set(
    "的了么吗呢啊吧呀哦嘛哈哇哪谁啥"
    "我你他她它咱"
    "是在有个这那"
    "把给让帮请就都也很太还"
    "和与或跟"
)

CJK_STOP_WORDS = {
    "猫猫",
    "猫咪",
    "一下",
    "怎么",
    "什么",
    "为什么",
    "可以",
    "能不能",
    "是不是",
    "有没有",
    "这个",
    "那个",
    "这些",
    "那些",
    "现在",
    "刚才",
    "今天",
    "昨天",
    "明天",
    "问题",
    "帮我",
    "告诉我",
    "记住",
    "记一下",
    "记忆",
    "记忆库",
    "忘掉",
    "忘记",
    "删除",
    "之前",
    "以前",
    "以后",
    "之后",
    "时候",
    "东西",
    "事情",
    "方面",
    "直接",
    "已经",
    "正在",
    "一下",
    "好的",
    "谢谢",
    "你好",
    "请问",
}

EN_STOP_WORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "to", "of", "in", "for", "on", "with", "at", "by", "from", "as", "into",
    "about", "and", "or", "but", "not", "no", "so", "if", "then", "than",
    "it", "its", "this", "that", "these", "those", "i", "me", "my", "we",
    "our", "you", "your", "he", "she", "they", "them", "can", "could",
    "would", "should", "will", "do", "does", "did", "have", "has", "had",
    "what", "when", "where", "why", "how", "which", "who", "please", "help",
    "remember", "recall", "forget", "memory", "memories", "cat",
}

_ASCII_TOKEN_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_+#.-]*")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]+")


def default_data_dir() -> Path:
    env_dir = os.environ.get("CAT_MEMORY_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    plugin_root = Path(__file__).resolve().parent.parent
    return plugin_root / "data"


def now_str() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def normalize_category(category: Optional[str]) -> str:
    if not category:
        return "note"
    c = str(category).strip().lower()
    aliases = {
        "pref": "preference",
        "preferences": "preference",
        "prefs": "preference",
        "habit": "preference",
        "user": "profile",
        "identity": "profile",
        "projects": "project",
        "decisions": "decision",
        "facts": "fact",
        "general": "note",
        "notes": "note",
        "misc": "note",
    }
    c = aliases.get(c, c)
    return c if c in VALID_CATEGORIES else "note"


def normalize_tags(tags: Optional[Any]) -> str:
    if tags is None:
        return ""
    if isinstance(tags, str):
        raw_items = re.split(r"[,，;；\n]+", tags)
    elif isinstance(tags, (list, tuple, set)):
        raw_items = [str(x) for x in tags]
    else:
        raw_items = [str(tags)]
    seen: Set[str] = set()
    cleaned: List[str] = []
    for item in raw_items:
        t = item.strip().lstrip("#")
        if not t:
            continue
        low = t.lower()
        if low not in seen:
            seen.add(low)
            cleaned.append(t)
    return ",".join(cleaned)


def split_tags(tags_str: str) -> List[str]:
    if not tags_str:
        return []
    return [t.strip() for t in tags_str.split(",") if t.strip()]


def tokenize_for_index(text: str) -> str:
    """Produce space-separated ASCII words and CJK bigrams for SQLite FTS5."""
    if not text:
        return ""
    tokens: List[str] = []
    for m in _ASCII_TOKEN_RE.finditer(text):
        tok = m.group(0).lower().strip("._-")
        if not tok:
            continue
        tokens.append(tok)
        # Also index sub-parts for dotted/hyphenated keys like pref.pkg_manager or zh-CN
        if any(sep in tok for sep in (".", "-", "_")):
            for sub in re.split(r"[._-]+", tok):
                if len(sub) >= 2:
                    tokens.append(sub)
    for m in _CJK_RUN_RE.finditer(text):
        run = m.group(0)
        if len(run) == 1:
            tokens.append(run)
        else:
            for i in range(len(run) - 1):
                tokens.append(run[i : i + 2])
    return " ".join(tokens)


def extract_query_terms(query: str) -> Tuple[List[str], List[str]]:
    """Return (fts_tokens, raw_phrases) extracted from a bilingual query."""
    if not query or not query.strip():
        return [], []

    fts_tokens: List[str] = []
    raw_phrases: List[str] = []
    seen_fts: Set[str] = set()
    seen_phrases: Set[str] = set()

    def add_fts(tok: str) -> None:
        if tok and tok not in seen_fts:
            seen_fts.add(tok)
            fts_tokens.append(tok)

    def add_phrase(ph: str) -> None:
        if ph and ph not in seen_phrases:
            seen_phrases.add(ph)
            raw_phrases.append(ph)

    # 1. Extract ASCII/English terms
    for m in _ASCII_TOKEN_RE.finditer(query):
        tok = m.group(0).lower().strip("._-")
        if not tok or len(tok) < 2 or tok in EN_STOP_WORDS:
            continue
        add_fts(tok)
        add_phrase(tok)
        if any(sep in tok for sep in (".", "-", "_")):
            for sub in re.split(r"[._-]+", tok):
                if len(sub) >= 2 and sub not in EN_STOP_WORDS:
                    add_fts(sub)

    # 2. Extract CJK chunks split by stop chars and stop words
    for m in _CJK_RUN_RE.finditer(query):
        run = m.group(0)
        # Split run on single stop characters
        buf: List[str] = []
        chunks: List[str] = []
        for ch in run:
            if ch in CJK_STOP_CHARS:
                if buf:
                    chunks.append("".join(buf))
                    buf = []
            else:
                buf.append(ch)
        if buf:
            chunks.append("".join(buf))

        for chunk in chunks:
            if not chunk or chunk in CJK_STOP_WORDS:
                continue
            if len(chunk) >= 2:
                add_phrase(chunk)
                for i in range(len(chunk) - 1):
                    bg = chunk[i : i + 2]
                    if bg not in CJK_STOP_WORDS:
                        add_fts(bg)
            elif len(chunk) == 1 and len(query.strip()) <= 4:
                # Keep 1-char CJK only when user explicitly queries something very short
                add_fts(chunk)
                add_phrase(chunk)

    return fts_tokens[:24], raw_phrases[:16]


def _escape_fts_token(tok: str) -> str:
    escaped = tok.replace('"', '""')
    return f'"{escaped}"'


class MemoryStore:
    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve() if data_dir else default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "memory.db"
        self.md_path = self.data_dir / "memories.md"
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT UNIQUE,
                    content TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'note',
                    tags TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    importance INTEGER NOT NULL DEFAULT 3,
                    source_conversation TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_recalled_at TEXT NOT NULL DEFAULT '',
                    recall_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    memory_id UNINDEXED,
                    content_tokens,
                    tags_tokens,
                    key_tokens,
                    category
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_pinned ON memories(pinned, importance DESC, updated_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_category ON memories(category, updated_at DESC)"
            )
        if not self.md_path.exists():
            self.sync_markdown()

    def _upsert_fts(
        self,
        conn: sqlite3.Connection,
        memory_id: int,
        content: str,
        tags: str,
        key: Optional[str],
        category: str,
    ) -> None:
        conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
        conn.execute(
            """
            INSERT INTO memories_fts (memory_id, content_tokens, tags_tokens, key_tokens, category)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                memory_id,
                tokenize_for_index(content),
                tokenize_for_index(tags.replace(",", " ")),
                tokenize_for_index(key or ""),
                category,
            ),
        )

    def _row_to_dict(self, row: sqlite3.Row, score: Optional[float] = None) -> Dict[str, Any]:
        item: Dict[str, Any] = {
            "id": int(row["id"]),
            "key": row["key"] or None,
            "content": row["content"],
            "category": row["category"],
            "tags": split_tags(row["tags"]),
            "pinned": bool(row["pinned"]),
            "importance": int(row["importance"]),
            "source_conversation": row["source_conversation"] or None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_recalled_at": row["last_recalled_at"] or None,
            "recall_count": int(row["recall_count"]),
        }
        if score is not None:
            item["score"] = round(float(score), 3)
        return item

    def remember(
        self,
        content: str,
        category: Optional[str] = None,
        tags: Optional[Any] = None,
        pinned: Optional[bool] = None,
        importance: Optional[int] = None,
        key: Optional[str] = None,
        memory_id: Optional[int] = None,
        source_conversation: str = "",
    ) -> Dict[str, Any]:
        content_clean = re.sub(r"\s+", " ", (content or "").strip())
        if not content_clean:
            raise ValueError("content must not be empty")

        key_clean = key.strip() if isinstance(key, str) and key.strip() else None
        ts = now_str()

        with self._connect() as conn:
            existing: Optional[sqlite3.Row] = None
            if memory_id is not None:
                existing = conn.execute(
                    "SELECT * FROM memories WHERE id = ?", (int(memory_id),)
                ).fetchone()
                if existing is None:
                    raise ValueError(f"Memory #{memory_id} not found")
            elif key_clean is not None:
                existing = conn.execute(
                    "SELECT * FROM memories WHERE key = ?", (key_clean,)
                ).fetchone()
            if existing is None:
                # Exact normalized content deduplication
                existing = conn.execute(
                    "SELECT * FROM memories WHERE lower(trim(content)) = lower(?)",
                    (content_clean,),
                ).fetchone()

            if existing is not None:
                eid = int(existing["id"])
                final_key = key_clean if key_clean is not None else existing["key"]
                final_cat = (
                    normalize_category(category)
                    if category is not None
                    else existing["category"]
                )
                if tags is not None:
                    merged_tags = split_tags(existing["tags"]) + split_tags(normalize_tags(tags))
                    final_tags = normalize_tags(merged_tags)
                else:
                    final_tags = existing["tags"]
                final_pinned = int(bool(pinned)) if pinned is not None else int(existing["pinned"])
                final_imp = (
                    max(1, min(5, int(importance)))
                    if importance is not None
                    else int(existing["importance"])
                )
                final_src = source_conversation or existing["source_conversation"]

                conn.execute(
                    """
                    UPDATE memories
                    SET key = ?, content = ?, category = ?, tags = ?,
                        pinned = ?, importance = ?, source_conversation = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        final_key,
                        content_clean,
                        final_cat,
                        final_tags,
                        final_pinned,
                        final_imp,
                        final_src,
                        ts,
                        eid,
                    ),
                )
                self._upsert_fts(conn, eid, content_clean, final_tags, final_key, final_cat)
                row = conn.execute("SELECT * FROM memories WHERE id = ?", (eid,)).fetchone()
                action = "updated"
            else:
                final_cat = normalize_category(category)
                final_tags = normalize_tags(tags)
                final_pinned = int(bool(pinned)) if pinned is not None else 0
                final_imp = max(1, min(5, int(importance))) if importance is not None else 3

                cur = conn.execute(
                    """
                    INSERT INTO memories (
                        key, content, category, tags, pinned, importance,
                        source_conversation, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key_clean,
                        content_clean,
                        final_cat,
                        final_tags,
                        final_pinned,
                        final_imp,
                        source_conversation or "",
                        ts,
                        ts,
                    ),
                )
                new_id = int(cur.lastrowid)
                self._upsert_fts(conn, new_id, content_clean, final_tags, key_clean, final_cat)
                row = conn.execute("SELECT * FROM memories WHERE id = ?", (new_id,)).fetchone()
                action = "created"

        self.sync_markdown()
        result = self._row_to_dict(row)
        return {"action": action, "memory": result, "markdown_path": str(self.md_path)}

    def pin_memory(
        self,
        memory_id: int,
        pinned: bool,
        importance: Optional[int] = None,
    ) -> Dict[str, Any]:
        ts = now_str()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (int(memory_id),)).fetchone()
            if row is None:
                raise ValueError(f"Memory #{memory_id} not found")
            new_imp = (
                max(1, min(5, int(importance)))
                if importance is not None
                else int(row["importance"])
            )
            conn.execute(
                "UPDATE memories SET pinned = ?, importance = ?, updated_at = ? WHERE id = ?",
                (int(bool(pinned)), new_imp, ts, int(memory_id)),
            )
            updated = conn.execute("SELECT * FROM memories WHERE id = ?", (int(memory_id),)).fetchone()
        self.sync_markdown()
        return {"action": "updated", "memory": self._row_to_dict(updated)}

    def forget(
        self,
        memory_id: Optional[int] = None,
        memory_ids: Optional[Sequence[int]] = None,
        key: Optional[str] = None,
    ) -> Dict[str, Any]:
        targets: List[Dict[str, Any]] = []
        with self._connect() as conn:
            ids_to_delete: List[int] = []
            if memory_id is not None:
                ids_to_delete.append(int(memory_id))
            if memory_ids:
                ids_to_delete.extend(int(i) for i in memory_ids)
            if key:
                row = conn.execute("SELECT id FROM memories WHERE key = ?", (key.strip(),)).fetchone()
                if row is not None:
                    ids_to_delete.append(int(row["id"]))

            unique_ids = sorted(set(ids_to_delete))
            for mid in unique_ids:
                row = conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
                if row is not None:
                    targets.append(self._row_to_dict(row))
                    conn.execute("DELETE FROM memories WHERE id = ?", (mid,))
                    conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (mid,))

        if targets:
            self.sync_markdown()
        return {
            "deleted_count": len(targets),
            "deleted": targets,
            "markdown_path": str(self.md_path),
        }

    def list_memories(
        self,
        category: Optional[str] = None,
        pinned_only: bool = False,
        limit: int = 50,
    ) -> Dict[str, Any]:
        limit = max(1, min(200, int(limit)))
        clauses: List[str] = []
        params: List[Any] = []
        if category:
            clauses.append("category = ?")
            params.append(normalize_category(category))
        if pinned_only:
            clauses.append("pinned = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM memories
            {where}
            ORDER BY pinned DESC, importance DESC, updated_at DESC
            LIMIT ?
        """
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            total = int(conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
            pinned_total = int(
                conn.execute("SELECT COUNT(*) FROM memories WHERE pinned = 1").fetchone()[0]
            )
        return {
            "total_count": total,
            "pinned_count": pinned_total,
            "returned_count": len(rows),
            "memories": [self._row_to_dict(r) for r in rows],
            "markdown_path": str(self.md_path),
            "db_path": str(self.db_path),
        }

    def get_session_core_memories(
        self,
        max_pinned: int = 25,
        max_recent_important: int = 5,
    ) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            pinned_rows = conn.execute(
                """
                SELECT * FROM memories
                WHERE pinned = 1
                ORDER BY importance DESC, updated_at DESC
                LIMIT ?
                """,
                (max_pinned,),
            ).fetchall()
            pinned_ids = {int(r["id"]) for r in pinned_rows}

            recent_rows = conn.execute(
                """
                SELECT * FROM memories
                WHERE pinned = 0 AND importance >= 4
                ORDER BY importance DESC, updated_at DESC
                LIMIT ?
                """,
                (max_recent_important,),
            ).fetchall()

        combined = [self._row_to_dict(r) for r in pinned_rows]
        for r in recent_rows:
            if int(r["id"]) not in pinned_ids:
                combined.append(self._row_to_dict(r))
        return combined

    def recall(
        self,
        query: Optional[str] = None,
        category: Optional[str] = None,
        tag: Optional[str] = None,
        pinned_only: bool = False,
        exclude_ids: Optional[Iterable[int]] = None,
        min_score: float = 0.0,
        limit: int = 10,
        touch_recall_stats: bool = True,
    ) -> List[Dict[str, Any]]:
        limit = max(1, min(50, int(limit)))
        excluded: Set[int] = {int(x) for x in (exclude_ids or [])}
        cat_filter = normalize_category(category) if category else None
        tag_filter = tag.strip().lower() if tag and tag.strip() else None

        fts_tokens, raw_phrases = extract_query_terms(query or "")

        # If no query text was given, behave as a filtered list
        if not (query or "").strip():
            listed = self.list_memories(category=cat_filter, pinned_only=pinned_only, limit=limit + len(excluded))
            results: List[Dict[str, Any]] = []
            for m in listed["memories"]:
                if m["id"] in excluded:
                    continue
                if tag_filter and not any(tag_filter in t.lower() for t in m["tags"]):
                    continue
                results.append(m)
                if len(results) >= limit:
                    break
            return results

        if not fts_tokens and not raw_phrases:
            return []

        bm25_scores: Dict[int, float] = {}
        candidate_ids: Set[int] = set()

        with self._connect() as conn:
            # 1. FTS5 search
            if fts_tokens:
                fts_expr = " OR ".join(_escape_fts_token(t) for t in fts_tokens)
                try:
                    fts_rows = conn.execute(
                        """
                        SELECT memory_id, bm25(memories_fts, 1.0, 2.0, 2.0, 0.5) AS rank
                        FROM memories_fts
                        WHERE memories_fts MATCH ?
                        ORDER BY rank ASC
                        LIMIT 60
                        """,
                        (fts_expr,),
                    ).fetchall()
                    for r in fts_rows:
                        mid = int(r["memory_id"])
                        candidate_ids.add(mid)
                        # bm25() in SQLite is negative (more negative = better)
                        bm25_scores[mid] = max(0.0, -float(r["rank"]))
                except sqlite3.OperationalError:
                    pass

            # 2. Direct substring fallback for exact phrases/tags/symbols
            for ph in raw_phrases[:8]:
                like_pat = f"%{ph}%"
                like_rows = conn.execute(
                    """
                    SELECT id FROM memories
                    WHERE lower(content) LIKE lower(?)
                       OR lower(tags) LIKE lower(?)
                       OR lower(coalesce(key, '')) LIKE lower(?)
                    LIMIT 30
                    """,
                    (like_pat, like_pat, like_pat),
                ).fetchall()
                for r in like_rows:
                    candidate_ids.add(int(r["id"]))

            # 3. Reverse tag check: catch memories whose tags appear verbatim inside continuous CJK sentences
            query_low = (query or "").lower()
            tagged_rows = conn.execute("SELECT id, tags FROM memories WHERE tags != ''").fetchall()
            for r in tagged_rows:
                for t in split_tags(r["tags"]):
                    tl = t.lower()
                    if len(tl) >= 2 and tl not in CJK_STOP_WORDS and tl not in EN_STOP_WORDS:
                        if tl in query_low:
                            candidate_ids.add(int(r["id"]))
                            break

            candidate_ids -= excluded
            if not candidate_ids:
                return []

            placeholders = ",".join("?" for _ in candidate_ids)
            rows = conn.execute(
                f"SELECT * FROM memories WHERE id IN ({placeholders})",
                list(candidate_ids),
            ).fetchall()

            scored: List[Tuple[float, sqlite3.Row]] = []
            for row in rows:
                mid = int(row["id"])
                if cat_filter and row["category"] != cat_filter:
                    continue
                if pinned_only and not row["pinned"]:
                    continue
                tags_list = split_tags(row["tags"])
                tags_lower = [t.lower() for t in tags_list]
                if tag_filter and not any(tag_filter in t for t in tags_lower):
                    continue

                content_low = row["content"].lower()
                key_low = (row["key"] or "").lower()
                combined_low = f"{content_low} {' '.join(tags_lower)} {key_low}"

                score = 0.0
                # FTS5 BM25 contribution (capped so rare single bigram doesn't dominate blindly)
                raw_bm25 = bm25_scores.get(mid, 0.0)
                if raw_bm25 > 0:
                    score += min(3.0, raw_bm25 * 0.45)

                # Distinct token matches (bigrams & English terms)
                matched_tokens = 0
                for tok in fts_tokens:
                    if tok in combined_low:
                        matched_tokens += 1
                score += matched_tokens * 1.1

                # Verbatim phrase matches (query phrase appears in memory)
                for ph in raw_phrases:
                    ph_low = ph.lower()
                    if ph_low in content_low:
                        score += 1.6 if len(ph_low) >= 3 else 1.2
                    if any(ph_low == t or ph_low in t for t in tags_lower):
                        score += 2.2
                    if key_low and ph_low in key_low:
                        score += 1.8

                # Reverse tag match (memory tag appears verbatim in the user's sentence)
                matched_tags = 0
                for tl in tags_lower:
                    if len(tl) >= 2 and tl not in CJK_STOP_WORDS and tl not in EN_STOP_WORDS:
                        if tl in query_low:
                            matched_tags += 1
                if matched_tags:
                    score += min(4.8, matched_tags * 2.2)

                # Small importance weighting (only when there is an actual lexical match)
                if score > 0:
                    score += int(row["importance"]) * 0.12

                if score >= min_score and score > 0:
                    scored.append((score, row))

            scored.sort(
                key=lambda pair: (pair[0], int(pair[1]["importance"]), pair[1]["updated_at"]),
                reverse=True,
            )
            top = scored[:limit]

            if touch_recall_stats and top:
                ts = now_str()
                for _, row in top:
                    conn.execute(
                        "UPDATE memories SET recall_count = recall_count + 1, last_recalled_at = ? WHERE id = ?",
                        (ts, int(row["id"])),
                    )

            return [self._row_to_dict(row, score=sc) for sc, row in top]

    def sync_markdown(self) -> Path:
        """Atomically write a clean, human-readable memories.md mirror."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM memories ORDER BY pinned DESC, importance DESC, updated_at DESC"
            ).fetchall()

        pinned = [r for r in rows if r["pinned"]]
        by_cat: Dict[str, List[sqlite3.Row]] = {c: [] for c in VALID_CATEGORIES}
        for r in rows:
            cat = r["category"] if r["category"] in by_cat else "note"
            by_cat[cat].append(r)

        lines: List[str] = [
            "# 🐱 Cat Memory — 本地长期记忆库",
            "",
            f"> 共 **{len(rows)}** 条记忆（其中核心常驻 **{len(pinned)}** 条） · 最后同步：`{now_str()}`",
            "> 本文件由 `memory.db` 自动生成，方便随时查阅。如需新增、修改或遗忘记忆，直接在任意 Antigravity 对话中告诉猫猫即可。",
            "",
        ]

        def fmt_item(r: sqlite3.Row) -> str:
            stars = "★" * int(r["importance"])
            meta_parts = [f"`#{r['id']}`"]
            if r["key"]:
                meta_parts.append(f"key:`{r['key']}`")
            tags = split_tags(r["tags"])
            if tags:
                meta_parts.append(" ".join(f"`#{t}`" for t in tags))
            meta_parts.append(stars)
            meta_parts.append(r["updated_at"][:10])
            return f"- {r['content']}  <sub>({' · '.join(meta_parts)})</sub>"

        if pinned:
            lines.append("## 📌 核心常驻记忆（每次新对话自动加载）")
            lines.append("")
            for r in pinned:
                lines.append(fmt_item(r))
            lines.append("")

        lines.append("## 🗂️ 全部分类记忆")
        lines.append("")

        if not rows:
            lines.append("_记忆库目前还是空的～ 在对话里告诉猫猫「记住……」或正常聊起你的偏好和项目背景，就会自动记录在这里。_")
            lines.append("")
        else:
            for cat in VALID_CATEGORIES:
                items = by_cat[cat]
                if not items:
                    continue
                lines.append(f"### {CATEGORY_LABELS[cat]}")
                lines.append("")
                for r in items:
                    pin_prefix = "📌 " if r["pinned"] else ""
                    lines.append(fmt_item(r).replace("- ", f"- {pin_prefix}", 1))
                lines.append("")

        content = "\n".join(lines).rstrip() + "\n"

        # Atomic write in same directory
        fd, tmp_name = tempfile.mkstemp(prefix=".memories_", suffix=".tmp", dir=str(self.data_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
            os.replace(tmp_name, str(self.md_path))
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return self.md_path
