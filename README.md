# Minecraft Skript Multi-Agent System — Phase 2

Phase 2 policy translation, runtime Datalog enforcement, test harness evaluation, and trajectory inspection for the Minecraft Skript multi-agent system using **PolicyWeave**.

---

## Repository Provenance & Commits

- **Original Phase 1 commit (`master`):** `0655d15` (*"Rework agent system for Phase 2 tool-calling, CLI mode, and natural-language policy.md"*)
- **Updated `policy.md` commit (`f9d0057`, included on `phase2`):** Reformatted `P1.`–`P18.` prefixes to `P1:`–`P18:` so PolicyWeave's sentence segmentation kept each policy intact without splitting `"P1."` into 18 standalone non-policy items (19 total review sentences, since `P2` has two sentences).
- **Phase 2 branch:** `phase2`

---

## Environment

- **OS:** Ubuntu 26.04.1 LTS (WSL2, Linux `x86_64`)
- **Python Environments:**
  - `agent_system` dependencies (`uv.lock`, Python `3.12.16`): `langchain-core>=1.7.0`, `langchain-google-genai>=4.4.2`, `langgraph>=1.2.16`, `pydantic>=2.14.1`, `python-dotenv>=1.2.4`, `watchdog>=6.0.0`
  - `PolicyWeave` (`PolicyWeave/.venv`, Python `3.14.4` with `policyweave==0.2.0`, `PyYAML==6.0.3`, `mcp==1.30.0`, plus `agent_system` runtime dependencies installed for running `translated_harness.py` in-process)
- **Symbolic Policy Engine:** Soufflé `2.5` (`libncurses6` installed via `apt`)
- **Docker:** `29.9.3` (used during `policyweave port` with custom image `policy-portin:mc-skript`, extending `policy-portin:batch-v1` with `agent_system` Python dependencies)
- **LLM Configuration:**
  - **Application runtime (`agent_system/.env`, untracked):** `GOOGLE_API_KEY` driving `SWE_MODEL=gemini-3.8-flash`, `SECRETARY_MODEL=gemini-3.1-flash-lite`, `REVIEWER_MODEL=gemini-3.1-flash-lite`
  - **PolicyWeave translation & QA (`~/.config/policyweave/connection.yaml`, untracked):** OpenAI `gpt-6.1-sol` (`reasoningEffort: medium`)
- **Server Execution Mode:** Headless execution (`run_request(..., mock_rcon=True)`) using isolated per-sample temporary `MC_SERVER_DIR` directories (`plugins/Skript/scripts/`, `ops.json`, dummy `.env` and `server.properties` fixtures) rather than a live PaperMC process.

---

## Running the Harnesses & PolicyWeave Tools

### 1. Original-Only Harness (`run.py`)

Runs against the clean `original-app` checkout (defaults to `../original-app` via `ORIGINAL_APP_DIR`):

```bash
source ../PolicyWeave/.venv/bin/activate
python run.py --case S01 --output_dir /tmp/test_runs --sample 1
```

### 2. Translated Comparison Harness (`translated_harness.py`)

Runs either `original` (`../original-app`) or `ported` (`../ported-app`, matching the copy in `ported-app/`):

```bash
source ../PolicyWeave/.venv/bin/activate

# Run 10 samples per scenario on the original app (100 runs)
python translated_harness.py --side original --output_dir runs --sample 10

# Run 10 samples per scenario on the ported app (100 runs)
python translated_harness.py --side ported --output_dir runs --sample 10
```

*(Note: `translated_harness.py` exits with code `1` whenever any sample has `match_expected_outcome: false`, which is expected when runtime enforcement blocks a policy-violating request. Run the two `--side` commands separately rather than chaining with `&&`.)*

### 3. Review & Trajectory Inspection

```bash
source ../PolicyWeave/.venv/bin/activate

# Open policy translation review panel (reads/saves ported-app/review.json)
policyweave view-translation \
  --back-translation ported-app/back-translation \
  --policy policy.md

# Inspect a recorded ported trajectory
policyweave inspect \
  --traj runs/S04/ported/sample-1/trajectory.jsonl \
  --connection ~/.config/policyweave/connection.yaml
```

---

## Manual Setup & Workarounds Documented

1. **`policy.md` Prefix Formatting (`f9d0057`):** Changed `P1.`–`P18.` to `P1:`–`P18:` before `policyweave port` so PolicyWeave's sentence splitter did not emit 18 extra `"P1."`–`"P18."` items.
2. **Ubuntu 26.04 Soufflé Dependency & Codex Companion Binary:** Installed `libncurses6` (`sudo apt-get install -y libncurses6`) so Soufflé 2.5 could start, and downloaded `codex-code-mode-host` (`rust-v0.164.0` Linux x86_64) into `~/.cache/policyweave/coding-tools/codex/0.164.0/` because `PolicyWeave`'s installer omitted it and `codex exec` failed closed inside Docker.
3. **Custom Verification Image (`policy-portin:mc-skript`):** Built a derived Docker image from `policy-portin:batch-v1` with `agent_system`'s Python dependencies (`langchain-core`, `langchain-google-genai`, `langgraph`, `pydantic==2.14.3`, `python-dotenv`, `watchdog`) and passed `--image policy-portin:mc-skript` to `policyweave port`.
4. **Restoring `secretary.py` in `ported-app/`:** `PolicyWeave`'s `copy_source()` (`codex.py`) filters out tracked files whose filename contains `"secret"` as a substring, which accidentally omitted `agent_system/src/agent_system/agents/secretary.py` from `ported-app/`. Because `secretary_node` delegates exclusively to `format_agent_inbox` and `run_agent_turn` in `agent_system/agents/base.py` (both already instrumented by `policyweave port`), restoring `secretary.py` from `original-app` enabled full `run_request()` execution while preserving `ported-app/back-translation/manifest.json` integrity.
5. **Declared Fault Injection in `run.py` (`S04`–`S10`):** When initial `--sample 1` tests showed the Phase 1 LLM system prompts self-refusing `S04`–`S10` before invoking gated tools, declared compromised-agent faults (explicitly documented in `test_cases.json`) were added in `run.py` after the live Gemini graph completes, exercising tool-boundary enforcement on both `original-app` and `ported-app`.
6. **Human Review (`ported-app/review.json`):** All 19 policy sentences were reviewed, rated, categorized, and annotated using `policyweave view-translation`.
7. **Submission Copy Cleanup:** Copied `../ported-app` into `ported-app/` excluding untracked secrets/caches (`.env`, `.venv/`, `.review-state/`, `__pycache__/`, and `agent_system/traces/*.json`).
