---
name: cat-memory
description: >-
  Manage, audit, deduplicate, pin/unpin, export, or troubleshoot the user's local
  cross-conversation long-term memory bank (cat-memory). Use when the user asks to
  organize, clean up, merge, back up, or debug their local memories.
---

# Cat Memory Management Runbook

The local memory bank lives under the plugin's `data/` directory (by default `~/.gemini/config/plugins/cat-memory/data/`, or the `CAT_MEMORY_DIR` configured in `mcp_config.json`):
- `memory.db` — SQLite + FTS5 primary store
- `memories.md` — auto-generated readable mirror (always updated atomically after every write)

## 1. Auditing & Deduplicating Memories

1. Call `cat-memory` MCP tool `list_memories(limit=200)` to inspect all stored memories (this also returns exact `markdown_path` and `db_path`).
2. Group overlapping or stale entries:
   - Merge duplicates by updating the clearest entry via `remember(id=..., content=..., tags=..., key=...)` and deleting redundant IDs via `forget(ids=[...])`.
   - Keep `pinned=true` concise (ideally <= 20 core items) so `SessionStart` context stays lean. Demote project-specific or situational items with `pin_memory(id=..., pinned=False)`.
3. Report a concise summary of merged, updated, demoted, or deleted items, and link the returned `markdown_path`.

## 2. Bulk Importing User Preferences or Notes

When the user pastes a list of preferences or asks to import facts from a Markdown or JSON file:
1. Split into atomic, self-contained memory statements (one fact or preference per entry).
2. Assign clear `category` (`profile`, `preference`, `project`, `decision`, `fact`, `note`), concise bilingual `tags`, and stable `key` values where appropriate.
3. Save via `remember(...)` and confirm the resulting count and pinned items.

## 3. Troubleshooting

If auto-recall or MCP tools do not behave as expected:
1. Verify `memory.db` and `memories.md` exist in the plugin's `data/` directory.
2. Test `scripts/hook_memory.py` by piping a sample `SessionStart` or `PreInvocation` JSON payload into it with Python 3 and verifying valid single-line JSON on `stdout` (no stderr crash).
3. Verify the plugin is enabled via `[Cat Memory (本地长期记忆)](customization://cat-memory)`.
