#!/usr/bin/env python3
"""Antigravity lifecycle hook handler for Cat Memory.

Supports:
- SessionStart: injects pinned core memories (plus top recent high-importance items)
  once at the start of a new conversation.
- PreInvocation: on invocationNum == 0 only, recalls turn-relevant memories not yet
  injected in this conversation and injects them as a concise systemMessage.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from memory_store import MemoryStore  # noqa: E402

MAX_SESSION_CHARS = 2800
MAX_TURN_CHARS = 1200
AUTO_RECALL_MIN_SCORE = 2.0
AUTO_RECALL_LIMIT = 5


def _state_file(payload: Dict[str, Any]) -> Path:
    conv_id = re.sub(r"[^a-zA-Z0-9._-]", "_", str(payload.get("conversationId") or "default"))
    art_dir = str(payload.get("artifactDirectoryPath") or "").strip()
    if art_dir:
        scratch = Path(art_dir) / "scratch"
        try:
            scratch.mkdir(parents=True, exist_ok=True)
            return scratch / ".cat_memory_hook_state.json"
        except OSError:
            pass
    return Path(tempfile.gettempdir()) / f"cat_memory_hook_{conv_id}.json"


def _load_injected_ids(state_path: Path, conv_id: str) -> Set[int]:
    try:
        if state_path.exists():
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("conversationId") == conv_id:
                raw = data.get("injectedIds") or []
                return {int(x) for x in raw}
    except Exception:
        pass
    return set()


def _save_injected_ids(state_path: Path, conv_id: str, ids: Set[int]) -> None:
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"conversationId": conv_id, "injectedIds": sorted(ids)}
        state_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _format_memory_lines(memories: List[Dict[str, Any]], max_chars: int) -> Tuple[List[str], Set[int]]:
    lines: List[str] = []
    included_ids: Set[int] = set()
    used = 0
    for m in memories:
        pin_mark = "📌 " if m.get("pinned") else ""
        tags = m.get("tags") or []
        tag_str = f" [{', '.join(tags)}]" if tags else ""
        cat = m.get("category") or "note"
        line = f"- {pin_mark}[#{m['id']} {cat}] {m['content']}{tag_str}"
        if used + len(line) + 1 > max_chars and lines:
            break
        lines.append(line)
        included_ids.add(int(m["id"]))
        used += len(line) + 1
    return lines, included_ids


def handle_session_start(store: MemoryStore, payload: Dict[str, Any]) -> Dict[str, Any]:
    core = store.get_session_core_memories(max_pinned=25, max_recent_important=5)
    if not core:
        return {}

    lines, included_ids = _format_memory_lines(core, MAX_SESSION_CHARS)
    if not lines:
        return {}

    conv_id = str(payload.get("conversationId") or "default")
    st_path = _state_file(payload)
    existing = _load_injected_ids(st_path, conv_id)
    _save_injected_ids(st_path, conv_id, existing | included_ids)

    msg = (
        '<cat_long_term_memory scope="session_start">\n'
        "以下是本地长期记忆库中的核心记忆（自动加载，请在对话中自然运用，不必机械复述标签）：\n"
        + "\n".join(lines)
        + "\n</cat_long_term_memory>"
    )
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": msg,
                }
            }
        ]
    }


def handle_pre_invocation(store: MemoryStore, payload: Dict[str, Any]) -> Dict[str, Any]:
    # Only fire once per user turn, not after tool-call follow-up invocations.
    if int(payload.get("invocationNum", 0)) != 0:
        return {}

    user_input = str(payload.get("lastUserInput") or "").strip()
    if len(user_input) < 2:
        return {}

    conv_id = str(payload.get("conversationId") or "default")
    st_path = _state_file(payload)
    already_injected = _load_injected_ids(st_path, conv_id)

    matches = store.recall(
        query=user_input,
        exclude_ids=already_injected,
        min_score=AUTO_RECALL_MIN_SCORE,
        limit=AUTO_RECALL_LIMIT,
        touch_recall_stats=True,
    )
    if not matches:
        return {}

    lines, included_ids = _format_memory_lines(matches, MAX_TURN_CHARS)
    if not lines:
        return {}

    _save_injected_ids(st_path, conv_id, already_injected | included_ids)

    msg = (
        '<cat_long_term_memory scope="turn_recall">\n'
        "与当前话题相关的本地长期记忆（按需参考，自然运用）：\n"
        + "\n".join(lines)
        + "\n</cat_long_term_memory>"
    )
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": msg,
                }
            }
        ],
        "terminationBehavior": "",
    }


def _ensure_utf8_stdio() -> None:
    """Force UTF-8 on stdio streams (prevents GBK/cp936 errors on Windows)."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> int:
    _ensure_utf8_stdio()
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}

        event = str(payload.get("hookEventName") or "")
        if not event:
            sys.stdout.write("{}\n")
            return 0

        store = MemoryStore()
        if event == "SessionStart":
            result = handle_session_start(store, payload)
        elif event == "PreInvocation":
            result = handle_pre_invocation(store, payload)
        else:
            result = {}

        sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
        return 0
    except Exception as exc:
        sys.stderr.write(f"[cat-memory hook] error: {exc}\n")
        sys.stdout.write("{}\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
