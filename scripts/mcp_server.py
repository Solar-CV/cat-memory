#!/usr/bin/env python3
"""Minimal zero-dependency MCP Stdio server for Cat Memory.

Implements JSON-RPC 2.0 over newline-delimited stdin/stdout (MCP 2024-11-05 / 2025-03-26).
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from memory_store import MemoryStore, VALID_CATEGORIES  # noqa: E402

SERVER_NAME = "cat-memory"
SERVER_VERSION = "1.0.0"
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "remember",
        "description": (
            "Save a new long-term memory or update an existing one (by id or key) in the local "
            "SQLite memory bank and sync memories.md. Use concise, atomic, self-contained statements "
            "for durable user preferences, personal background, ongoing projects, or important decisions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "Concise, self-contained memory statement (e.g. '用户前端项目偏好使用 pnpm 而非 npm').",
                },
                "category": {
                    "type": "string",
                    "enum": list(VALID_CATEGORIES),
                    "description": "Category: profile, preference, project, decision, fact, or note.",
                    "default": "note",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Short Chinese/English keywords for easier retrieval.",
                },
                "pinned": {
                    "type": "boolean",
                    "description": "If true, always auto-injected at SessionStart of every new conversation (reserve for core identity, lasting preferences, or key ongoing context).",
                    "default": False,
                },
                "importance": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5,
                    "description": "Importance from 1 (low) to 5 (critical). Default 3.",
                    "default": 3,
                },
                "key": {
                    "type": "string",
                    "description": "Optional stable semantic slug (e.g. 'pref.pkg_manager', 'profile.role') so later updates overwrite cleanly without duplicates.",
                },
                "id": {
                    "type": "integer",
                    "description": "Optional existing memory ID to update in place.",
                },
            },
            "required": ["content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "recall",
        "description": (
            "Search the local long-term memory bank using Chinese/English keywords, category, or tag. "
            "Call this whenever the user references past preferences, projects, habits, or decisions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search keywords or natural-language query (Chinese or English).",
                },
                "category": {
                    "type": "string",
                    "enum": list(VALID_CATEGORIES),
                    "description": "Optional category filter.",
                },
                "tag": {
                    "type": "string",
                    "description": "Optional tag substring filter.",
                },
                "pinned_only": {
                    "type": "boolean",
                    "description": "Only return pinned core memories.",
                    "default": False,
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "description": "Maximum number of results to return (default 10).",
                    "default": 10,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_memories",
        "description": (
            "List saved memories ordered by pinned status, importance, and recency, along with total counts "
            "and the path to memories.md. Use when the user asks what you remember about them or wants to review/audit memories."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": list(VALID_CATEGORIES),
                    "description": "Optional category filter.",
                },
                "pinned_only": {
                    "type": "boolean",
                    "description": "Only list pinned core memories.",
                    "default": False,
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 200,
                    "description": "Maximum number of memories to return (default 50).",
                    "default": 50,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "forget",
        "description": (
            "Permanently delete one or more memories by id, ids, or key and sync memories.md. "
            "If the user asks to forget a topic without specifying an ID, call recall first to find the exact ID."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "integer",
                    "description": "Single memory ID to delete.",
                },
                "ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "List of memory IDs to delete.",
                },
                "key": {
                    "type": "string",
                    "description": "Semantic key of the memory to delete.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "pin_memory",
        "description": (
            "Pin or unpin an existing memory (pinned memories are automatically loaded on every new conversation) "
            "and optionally update its importance."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "integer",
                    "description": "Memory ID to update.",
                },
                "pinned": {
                    "type": "boolean",
                    "description": "True to always load on SessionStart, False to recall on demand only.",
                },
                "importance": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5,
                    "description": "Optional new importance score (1-5).",
                },
            },
            "required": ["id", "pinned"],
            "additionalProperties": False,
        },
    },
]


def _write_message(payload: Dict[str, Any]) -> None:
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _reply_result(req_id: Any, result: Dict[str, Any]) -> None:
    _write_message({"jsonrpc": "2.0", "id": req_id, "result": result})


def _reply_error(req_id: Any, code: int, message: str, data: Optional[Any] = None) -> None:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    _write_message({"jsonrpc": "2.0", "id": req_id, "error": err})


def _handle_tool_call(store: MemoryStore, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    try:
        if name == "remember":
            res = store.remember(
                content=args.get("content", ""),
                category=args.get("category"),
                tags=args.get("tags"),
                pinned=args.get("pinned"),
                importance=args.get("importance"),
                key=args.get("key"),
                memory_id=args.get("id"),
            )
        elif name == "recall":
            matches = store.recall(
                query=args.get("query"),
                category=args.get("category"),
                tag=args.get("tag"),
                pinned_only=bool(args.get("pinned_only", False)),
                limit=int(args.get("limit", 10)),
            )
            res = {
                "count": len(matches),
                "memories": matches,
                "markdown_path": str(store.md_path),
            }
        elif name == "list_memories":
            res = store.list_memories(
                category=args.get("category"),
                pinned_only=bool(args.get("pinned_only", False)),
                limit=int(args.get("limit", 50)),
            )
        elif name == "forget":
            if (
                args.get("id") is None
                and not args.get("ids")
                and not args.get("key")
            ):
                raise ValueError("Provide at least one of: id, ids, or key")
            res = store.forget(
                memory_id=args.get("id"),
                memory_ids=args.get("ids"),
                key=args.get("key"),
            )
        elif name == "pin_memory":
            res = store.pin_memory(
                memory_id=int(args["id"]),
                pinned=bool(args["pinned"]),
                importance=args.get("importance"),
            )
        else:
            return {
                "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
                "isError": True,
            }

        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
            "isError": False,
        }
    except Exception as exc:
        sys.stderr.write(f"[cat-memory] tool {name} error: {exc}\n")
        return {
            "content": [{"type": "text", "text": f"Error executing {name}: {exc}"}],
            "isError": True,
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
    store = MemoryStore()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            _reply_error(None, -32700, f"Parse error: {exc}")
            continue

        if not isinstance(msg, dict):
            _reply_error(None, -32600, "Invalid Request: expected JSON object")
            continue

        method = msg.get("method")
        req_id = msg.get("id")
        is_notification = "id" not in msg
        params = msg.get("params") or {}

        if is_notification:
            # Notifications (e.g. notifications/initialized, notifications/cancelled) expect no reply.
            continue

        try:
            if method == "initialize":
                client_ver = params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
                _reply_result(
                    req_id,
                    {
                        "protocolVersion": client_ver,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    },
                )
            elif method == "ping":
                _reply_result(req_id, {})
            elif method == "tools/list":
                _reply_result(req_id, {"tools": TOOLS})
            elif method == "tools/call":
                tool_name = params.get("name", "")
                tool_args = params.get("arguments") or {}
                if not isinstance(tool_args, dict):
                    _reply_error(req_id, -32602, "Invalid params: arguments must be an object")
                else:
                    _reply_result(req_id, _handle_tool_call(store, tool_name, tool_args))
            elif method == "resources/list":
                _reply_result(req_id, {"resources": []})
            elif method == "prompts/list":
                _reply_result(req_id, {"prompts": []})
            else:
                _reply_error(req_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            sys.stderr.write(traceback.format_exc())
            _reply_error(req_id, -32603, f"Internal error: {exc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
