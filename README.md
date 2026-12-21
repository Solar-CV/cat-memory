# 🐱 Cat Memory — Local Cross-Conversation Long-Term Memory Plugin for Antigravity

一套**纯本地、零云端依赖、零第三方 Python 包**的 Google Antigravity 跨对话长期记忆插件，支持 **macOS / Windows / Linux**，也能通过标准 MCP 协议与 Codex 等其他本地 Agent 共享同一份记忆库。

## ✨ 核心特性

- **SQLite + FTS5 中英文双语检索** (`scripts/memory_store.py`)
  - 内置中文双字（Bigram）分词、英文词项索引与标签反查，即使在连续无空格中文长句里也能精准召回两字词（无需安装 `jieba` 或外部向量服务）。
  - 支持按语义 `key` 自动覆盖更新、内容去重与标签合并。
- **可读 Markdown 自动镜像** (`data/memories.md`)
  - 每次增、删、改记忆后自动原子同步生成一份分类清晰的 `memories.md`，随时可直接打开查阅。
- **标准 Stdio MCP Server** (`scripts/mcp_server.py`)
  - 提供 5 个工具：`remember`、`recall`、`list_memories`、`forget`、`pin_memory`。
  - 任何支持 Stdio MCP 的本地客户端（如 Codex、Claude Code 等）都可以接入同一个记忆库实现双向共享。
- **跨对话自动回忆 Hooks** (`hooks.json` + `scripts/hook_memory.py`)
  - `SessionStart`：每次新开对话自动注入核心常驻记忆（`pinned` + 近期高重要度条目）。
  - `PreInvocation`：每轮用户发消息时（仅 `invocationNum == 0`）按话题检索相关历史记忆并自动注入，同一会话内自动去重，闲聊不误触发。
- **常驻行为规则 + 整理技能** (`rules/AGENTS.md` & `skills/cat-memory/SKILL.md`)
  - 支持“显式记住/忘掉/查看”与“自然对话中自动捕捉长期偏好并透明告知”，同时严禁自动记录密码、Token 等敏感信息。

---

## 🚀 快速安装（macOS / Windows / Linux 通用）

前置条件：任意版本 **Python 3.9+**（标准库自带 `sqlite3` 且支持 FTS5，无需 `pip install`）。

```bash
git clone https://github.com/Solar-CV/cat-memory.git
cd cat-memory

# macOS / Linux
python3 install.py

# Windows (PowerShell / CMD)
python install.py
```

`install.py` 会自动完成：
1. 检测当前机器的 Python 3 绝对路径和 SQLite FTS5 支持；
2. 将插件安装到 `~/.gemini/config/plugins/cat-memory/`（绝不覆盖已有 `data/memory.db`）；
3. 生成适配当前操作系统的 `mcp_config.json`（含 `PYTHONUTF8=1` 防 Windows 中文乱码）和 `hooks.json`；
4. 初始化本地数据库并同步 `data/memories.md`；
5. 在临时目录跑一遍 MCP Stdio 握手、中文检索以及 `SessionStart` / `PreInvocation` Hook 全链路自检。

安装完成后，Antigravity 会自动发现并启用插件（也可在 **Customizations → Plugins** 中随时一键开关；如果刚安装完界面列表未刷新，重启一次客户端即可看到）。

### 可选参数

```bash
# 从导出的 JSON 备份合并导入历史记忆
python3 install.py --import-json /path/to/memories_export.json

# 自定义记忆数据存放目录
python3 install.py --data-dir /path/to/custom/data
```

---

## 🤝 与 Codex / 其他本地 Agent 共享记忆

安装脚本末尾会打印一段当前机器的 MCP 配置，直接加入 Codex 或其他支持 Stdio MCP 的客户端配置中，即可和 Antigravity 实时读写同一份本地记忆库：

```json
{
  "command": "<your-python3-path>",
  "args": ["<plugin-dir>/scripts/mcp_server.py"],
  "env": {
    "CAT_MEMORY_DIR": "<plugin-dir>/data",
    "PYTHONUTF8": "1",
    "PYTHONIOENCODING": "utf-8"
  }
}
```

---

## 📁 目录结构

```text
cat-memory/
├── plugin.json                    # Antigravity 插件清单
├── mcp_config.json                # MCP Server 配置模板（install.py 会写入本机路径）
├── hooks.json                     # SessionStart / PreInvocation 钩子配置
├── install.py                     # macOS / Windows / Linux 通用一键安装与自检脚本
├── assets/
│   └── logo.svg                   # 插件图标
├── scripts/
│   ├── memory_store.py            # SQLite + FTS5 引擎与 memories.md 自动同步
│   ├── mcp_server.py              # 零依赖 Stdio MCP Server
│   └── hook_memory.py             # 生命周期 Hook 处理脚本
├── rules/
│   └── AGENTS.md                  # 记忆读写与自动捕捉行为规则
└── skills/
    └── cat-memory/
        └── SKILL.md               # 记忆库整理、去重与排障指南
```

## 🔒 隐私说明

- 所有记忆仅保存在本机 `data/memory.db` 与 `data/memories.md` 中，不上传任何第三方云服务。
- 仓库 `.gitignore` 已默认忽略 `data/`、所有 `.db` / `.db-wal` / `.db-shm` 文件以及 `memories.md`、`memories_export.json`，避免误提交个人隐私数据。

## License

MIT
