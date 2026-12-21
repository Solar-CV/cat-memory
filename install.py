#!/usr/bin/env python3
"""Cross-platform installer for the Cat Memory Antigravity plugin (macOS / Windows / Linux).

Usage:
    python3 install.py
    python install.py --import-json path/to/memories_export.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional


def ensure_utf8_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Install and configure Cat Memory plugin for Antigravity."
    )
    parser.add_argument(
        "--target",
        type=str,
        default="",
        help="Override target plugin directory (default: ~/.gemini/config/plugins/cat-memory)",
    )
    parser.add_argument(
        "--data-dir",
        type=str,
        default="",
        help="Override data directory for memory.db and memories.md (default: <target>/data)",
    )
    parser.add_argument(
        "--import-json",
        type=str,
        default="",
        help="Optional path to a memories_export.json file to import/merge after installation.",
    )
    parser.add_argument(
        "--skip-test",
        action="store_true",
        help="Skip isolated MCP & Hook self-test.",
    )
    return parser.parse_args()


def run_self_test(python_exe: str, target_dir: Path, mcp_script: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        env = os.environ.copy()
        env["CAT_MEMORY_DIR"] = tmpdir
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        proc = subprocess.Popen(
            [python_exe, mcp_script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        assert proc.stdin and proc.stdout and proc.stderr

        def rpc(obj: dict) -> Optional[dict]:
            proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            if "id" in obj:
                line = proc.stdout.readline()
                assert line, f"EOF waiting for reply to {obj}"
                return json.loads(line)
            return None

        init_resp = rpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "cat-memory-installer", "version": "1.0"},
                },
            }
        )
        assert init_resp and "tools" in init_resp["result"]["capabilities"], init_resp
        rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})

        rem1 = rpc(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "remember",
                    "arguments": {
                        "content": "自检核心记忆：偏好使用简体中文和 pnpm",
                        "category": "preference",
                        "tags": ["简体中文", "pnpm"],
                        "pinned": True,
                        "importance": 5,
                        "key": "selftest.core",
                    },
                },
            }
        )
        assert rem1 and not rem1["result"]["isError"], rem1

        rem2 = rpc(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "remember",
                    "arguments": {
                        "content": "自检按需记忆：喜欢冰美式咖啡",
                        "category": "preference",
                        "tags": ["咖啡", "冰美式"],
                        "pinned": False,
                        "importance": 3,
                    },
                },
            }
        )
        assert rem2 and not rem2["result"]["isError"], rem2

        proc.stdin.close()
        proc.wait(timeout=5)
        err_text = proc.stderr.read()
        assert err_text == "", f"MCP stderr not empty: {err_text}"

        hook_script = str(target_dir / "scripts" / "hook_memory.py")
        ss_proc = subprocess.run(
            [python_exe, "-X", "utf8", hook_script],
            input=json.dumps(
                {
                    "hookEventName": "SessionStart",
                    "conversationId": "selftest-conv",
                    "artifactDirectoryPath": tmpdir,
                },
                ensure_ascii=False,
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(target_dir),
            env=env,
            check=True,
        )
        assert ss_proc.stderr == "", ss_proc.stderr
        ss_out = json.loads(ss_proc.stdout)
        assert "injectSteps" in ss_out and "pnpm" in ss_out["injectSteps"][0]["systemMessage"]["systemMessage"]

        pi_proc = subprocess.run(
            [python_exe, "-X", "utf8", hook_script],
            input=json.dumps(
                {
                    "hookEventName": "PreInvocation",
                    "invocationNum": 0,
                    "lastUserInput": "下午帮我推荐一杯咖啡",
                    "conversationId": "selftest-conv",
                    "artifactDirectoryPath": tmpdir,
                },
                ensure_ascii=False,
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(target_dir),
            env=env,
            check=True,
        )
        assert pi_proc.stderr == "", pi_proc.stderr
        pi_out = json.loads(pi_proc.stdout)
        assert "injectSteps" in pi_out and "冰美式" in pi_out["injectSteps"][0]["systemMessage"]["systemMessage"]


def main() -> int:
    ensure_utf8_stdio()
    args = parse_args()

    repo_dir = Path(__file__).resolve().parent
    python_exe = str(Path(sys.executable).resolve())
    target_dir = (
        Path(args.target).expanduser().resolve()
        if args.target
        else (Path.home() / ".gemini" / "config" / "plugins" / "cat-memory")
    )
    data_dir = (
        Path(args.data_dir).expanduser().resolve()
        if args.data_dir
        else (target_dir / "data")
    )

    print(f"[1/5] Checking Python & SQLite FTS5: {python_exe} (Python {sys.version.split()[0]})")
    con = sqlite3.connect(":memory:")
    con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
    con.close()
    print(f"      SQLite {sqlite3.sqlite_version} FTS5 OK")

    print(f"[2/5] Installing plugin files to: {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)
    for rel in ("plugin.json", "README.md", "LICENSE", "assets", "scripts", "rules", "skills"):
        src = repo_dir / rel
        dst = target_dir / rel
        if not src.exists():
            continue
        if src.resolve() == dst.resolve():
            continue
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy2(src, dst)

    data_dir.mkdir(parents=True, exist_ok=True)

    print("[3/5] Generating OS-specific mcp_config.json and hooks.json...")
    mcp_script = str(target_dir / "scripts" / "mcp_server.py")
    data_dir_str = str(data_dir)
    md_path_str = str(data_dir / "memories.md")

    mcp_config = {
        "mcpServers": {
            "cat-memory": {
                "command": python_exe,
                "args": [mcp_script],
                "env": {
                    "CAT_MEMORY_DIR": data_dir_str,
                    "PYTHONUTF8": "1",
                    "PYTHONIOENCODING": "utf-8",
                },
            }
        }
    }
    (target_dir / "mcp_config.json").write_text(
        json.dumps(mcp_config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    if os.name == "nt":
        hook_cmd = f'"{python_exe}" -X utf8 scripts\\hook_memory.py'
    else:
        hook_cmd = f'"{python_exe}" -X utf8 ./scripts/hook_memory.py'

    hooks_config = {
        "cat-memory-recall": {
            "SessionStart": [{"type": "command", "command": hook_cmd, "timeout": 5}],
            "PreInvocation": [{"type": "command", "command": hook_cmd, "timeout": 5}],
        }
    }
    (target_dir / "hooks.json").write_text(
        json.dumps(hooks_config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Update local paths inside installed AGENTS.md so links point to this machine's memories.md
    agents_md = target_dir / "rules" / "AGENTS.md"
    if agents_md.exists():
        txt = agents_md.read_text(encoding="utf-8")
        txt = txt.replace("~/.gemini/config/plugins/cat-memory/data/memories.md", md_path_str)
        agents_md.write_text(txt, encoding="utf-8")

    print("[4/5] Initializing memory store & syncing memories.md...")
    sys.path.insert(0, str(target_dir / "scripts"))
    from memory_store import MemoryStore  # noqa: E402

    store = MemoryStore(data_dir)

    if args.import_json:
        imp_path = Path(args.import_json).expanduser().resolve()
        items = json.loads(imp_path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise ValueError(f"Expected JSON array in {imp_path}")
        imported = 0
        for item in items:
            if not isinstance(item, dict) or not item.get("content"):
                continue
            store.remember(
                content=item["content"],
                category=item.get("category"),
                tags=item.get("tags"),
                pinned=item.get("pinned"),
                importance=item.get("importance"),
                key=item.get("key"),
            )
            imported += 1
        print(f"      Imported/merged {imported} memories from {imp_path}")

    store.sync_markdown()
    info = store.list_memories(limit=5)
    print(f"      Live store ready: {info['total_count']} memories ({info['pinned_count']} pinned)")

    if args.skip_test:
        print("[5/5] Self-test skipped (--skip-test).")
    else:
        print("[5/5] Running isolated MCP & Hook self-test...")
        run_self_test(python_exe, target_dir, mcp_script)
        print("      All MCP & Hook tests passed!")

    print("\nCat Memory installed successfully!")
    print(f"  Plugin dir      : {target_dir}")
    print(f"  Database        : {data_dir / 'memory.db'}")
    print(f"  Markdown mirror : {data_dir / 'memories.md'}")
    print("\nTo share the same memory bank with Codex or another MCP client, add this MCP server:")
    print(json.dumps(mcp_config["mcpServers"]["cat-memory"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
