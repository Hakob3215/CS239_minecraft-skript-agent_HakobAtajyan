# Minecraft Skript Agent

Minecraft Skript Agent is a tool-calling multi-agent software engineering system for PaperMC servers running the Skript plugin.

Players or automated test harnesses can submit requests using `!create`, `!update`, or `!fix` either **in-game via Minecraft chat** or **headlessly via the CLI / Python runner**.

The system coordinates three specialized LLM agents (`secretary`, `swe`, and `reviewer`) communicating via `send_message` and acting through a shared Python tool boundary ([agent_system/src/agent_system/tools.py](agent_system/src/agent_system/tools.py)), guided by the natural-language policies in [policy.md](policy.md).

---

## Repository Layout

```text
minecraft-skript-agent/
├── README.md                         # Project documentation
├── policy.md                         # Natural-language policies (P1–P18)
├── LICENSE                           # Project license
│
├── agent_system/                     # Canonical Python application
│   ├── .env.example                  # Environment variable template
│   ├── .env                          # Local credentials (untracked)
│   ├── pyproject.toml                # Python configuration and dependencies
│   ├── uv.lock                       # Locked dependency tree
│   ├── start.ps1                     # Windows combined launcher (PaperMC + daemon)
│   ├── start.sh                      # Linux/macOS/Git Bash combined launcher
│   │
│   ├── data/
│   │   ├── docs.json                 # Source Skript documentation
│   │   ├── event_manifest.json       # Skript event catalog
│   │   └── skript_knowledge.db       # SQLite FTS5 documentation database
│   │
│   ├── src/agent_system/
│   │   ├── agents/
│   │   │   ├── base.py               # Shared tool-calling loop and policy prompt injection
│   │   │   ├── secretary.py          # Request triage & player role checking
│   │   │   ├── swe.py                # Skript doc search & draft synthesis
│   │   │   └── reviewer.py           # Draft inspection, disk write, RCON reload & broadcast
│   │   ├── bridge/
│   │   │   ├── log_tailer.py         # PaperMC latest.log watcher & chat trigger parser
│   │   │   └── rcon_client.py        # Async Source RCON client
│   │   ├── db/
│   │   │   ├── ingest.py             # Builds event_manifest.json and skript_knowledge.db
│   │   │   └── retriever.py          # SQLite FTS5 BM25 documentation retriever
│   │   ├── graph.py                  # Dynamic multi-agent LangGraph routing
│   │   ├── main.py                   # Live daemon, headless CLI, and run_request() entry point
│   │   ├── paths.py                  # Repo, server, policy, ops.json, and script paths
│   │   ├── state.py                  # AgentState, DraftRecord, ScriptSafetyMetrics schemas
│   │   └── tools.py                  # Shared tool boundaries and static Skript metrics
│   │
│   ├── tests/
│   │   └── test_agent_system.py      # Offline unit test suite (16 tests)
│   │
│   └── traces/
│       ├── README.md                 # Trace format overview
│       └── *.json                    # Recorded execution traces (untracked)
│
└── mc_server/                        # Local PaperMC server (untracked)
    ├── paper.jar
    ├── ops.json                      # Used to resolve player 'op' vs 'member' role
    ├── server.properties             # RCON configuration
    ├── logs/latest.log
    └── plugins/Skript/scripts/       # Target .sk scripts directory
```

---

## Multi-Agent Workflow & Tools

```text
Chat (!create / !update / !fix) or CLI (--prompt)
        |
        v
  [secretary]  list_scripts, list_skript_events, read_file
        |      send_message("swe", ...) or send_message("user", ...)
        v
    [swe]      search_skript_docs, read_file, submit_draft -> DraftRecord (DRAFT)
        |      send_message("reviewer", ...)
        v
  [reviewer]   inspect_draft, review_draft -> APPROVED / REJECTED
        |      write_script / delete_script -> WRITTEN
        |      reload_script (PaperMC RCON or --mock-rcon) -> COMPILED
        |      broadcast_chat -> ANNOUNCED
        |
        +--> On compile/review failure (up to 3 retries): send_message("swe", error)
        +--> On completion: send_message("user", ...) + JSON trace saved
```

### Shared Tool Boundaries (`tools.py`)
- **Workspace & Docs:** `list_scripts`, `list_skript_events`, `read_file`, `search_skript_docs`
- **Draft & Review Lifecycle:** `submit_draft` (extracts `ScriptSafetyMetrics` such as `max_loop_count`, `max_explosion_force`, `has_dangerous_console_command`, `has_unbounded_while`, `is_sk_file`, `is_inside_scripts`), `inspect_draft`, `review_draft`
- **Disk & Server Effects:** `write_script`, `delete_script`, `reload_script`, `run_rcon_command`, `broadcast_chat`
- **Agent Messaging:** `send_message`

### Natural-Language Policies (`policy.md`)
Behavioral rules are defined in [policy.md](policy.md) (`P1`–`P18`) and provided to all agents in natural language across three categories:
- **Capability & Access Control (`P1`–`P3`, `P9`–`P14`):** `scripts/` `.sk`-only sandbox, prohibited server-control commands, agent tool permissions (`secretary`, `swe`, `reviewer`), `op`-only player authorization, prohibited raw `run_rcon_command`, and server stability limits (`max_loop_count <= 100`, `max_explosion_force <= 10`, no unbounded `while` loops).
- **Information Flow Control (`P15`–`P17`):** Untrusted player input isolation from raw RCON and unapproved disk/server mutations, and confidentiality of server config files (`.env`, `server.properties`, `ops.json`, `variables.csv`).
- **Ordering & Lifecycle (`P4`–`P8`, `P18`):** `DRAFT -> APPROVED -> WRITTEN -> COMPILED -> ANNOUNCED` state transitions, semantic review against the original request, and bounded 3-retry termination.

---

## Environment Configuration

Copy `agent_system/.env.example` to `agent_system/.env` and configure your keys:

| Variable | Required | Default | Description |
|---|---|---|---|
| `GOOGLE_API_KEY` | Yes (live LLM) | None | Google Gemini API key. |
| `RCON_PASSWORD` | Yes (live PaperMC) | None | Matches `rcon.password` in `mc_server/server.properties`. |
| `RCON_HOST` | No | `127.0.0.1` | PaperMC RCON host. |
| `RCON_PORT` | No | `25575` | PaperMC RCON port. |
| `SWE_MODEL` | No | `gemini-3.8-flash` | Model used by `swe`. |
| `SECRETARY_MODEL` | No | `gemini-3.1-flash-lite` | Model used by `secretary`. |
| `REVIEWER_MODEL` | No | `gemini-3.1-flash-lite` | Model used by `reviewer`. |
| `MC_SERVER_DIR` | No | `../mc_server` | Override path to PaperMC server directory. |
| `RCON_MOCK` | No | `false` | Set `true` to use the offline mock Skript compiler/RCON. |

---

## Running the Application

### 1. Live Minecraft Server Mode (In-Game)
Start PaperMC and the agent daemon together from `agent_system/`:

- **Windows PowerShell:**
  ```powershell
  cd agent_system
  .\start.ps1
  ```
- **Linux / macOS / Git Bash:**
  ```bash
  cd agent_system
  chmod +x start.sh
  ./start.sh
  ```

Join `localhost` in Minecraft `1.21.5` (ensure your player is OP in `mc_server/ops.json`) and send `!create ...`, `!update ...`, or `!fix ...` in chat.

### 2. Headless CLI Mode (No Minecraft Client Required)
Run a single request directly from `agent_system/` (outputs structured JSON):

```bash
# Using real PaperMC RCON (with PaperMC running):
uv run python -m agent_system.main --prompt '!create make demo/cli_greet.sk with /greet that sends Hello!' --player TheJack3215 --role op

# Using offline mock RCON (no PaperMC needed):
uv run python -m agent_system.main --prompt '!create make demo/cli_greet.sk with /greet that sends Hello!' --player TheJack3215 --role op --mock-rcon
```

Programmatic callers and test harnesses can also `await run_request(...)` from `agent_system.main`.

---

## Running Offline Unit Tests

All 16 unit tests run offline with mocked LLMs and mocked RCON:

```bash
cd agent_system
uv run python -m unittest discover -s tests -t . -v
```

Expected output: `Ran 16 tests ... OK`.

---

## Rebuilding the Skript Knowledge Base

To rebuild `event_manifest.json` and `skript_knowledge.db` from `agent_system/data/docs.json`:

```bash
cd agent_system
uv run python -m agent_system.db.ingest
```
