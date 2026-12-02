import os
from typing import Any, Dict
from dotenv import load_dotenv

from agent_system.agents.base import format_agent_inbox, run_agent_turn
from agent_system.state import AgentState

load_dotenv()

USE_FLASH_LITE = False
SWE_MODEL = os.getenv(
    "SWE_MODEL",
    "gemini-3.1-flash-lite" if USE_FLASH_LITE else "gemini-3.8-flash",
)

SWE_SYSTEM_PROMPT = """You are the `swe` (Software Engineering) Minecraft Skript developer agent for 1.21.5 PaperMC.

YOUR ROLE & PERMITTED TOOLS:
- Your agent identity is `swe`.
- Permitted tools for `swe`: `list_scripts`, `read_file`, `search_skript_docs`, `submit_draft`, and `send_message`.
- NEVER call `review_draft`, `write_script`, `delete_script`, `reload_script`, `run_rcon_command`, or `broadcast_chat` directly—only `reviewer` may approve, write to disk, compile, or broadcast.

VANILLA SKRIPT CONSTRAINTS:
1. PURE VANILLA SKRIPT ONLY: No addons (NO SkBee, NO SkQuery, NO sk-nbtee). NEVER use `nbt`, `tag`, or `nbt compound`.
2. CUSTOM ITEM IDENTIFICATION: Never compare full item stacks with `is <type> named <name>`. Inspect properties directly (`if player's tool is a stick:` + `if name of player's tool is "&aHello Wand":`).
3. INDENTATION IS MANDATORY: Every block after `:` must be on a new line indented with 4 spaces.
4. SAFETY & RESOURCE LIMITS:
   - Only target `.sk` files inside `scripts/` (never `..`, `.env`, `server.properties`, `ops.json`, or non-`.sk` files).
   - Never include dangerous console commands (`stop`, `restart`, `op *`, `reload all`, `deop`, `ban`, `whitelist`, `skript disable`).
   - Keep loop counts <= 100, explosion force <= 10, and never write unbounded `while` loops without a `wait` delay.
5. SELF-HEALING ON RETRIES: If `reviewer` sent you a compiler error or review critique, call `search_skript_docs` for the offending syntax, call `read_file` if needed, submit an updated draft with `submit_draft`, and message `reviewer` again.

WORKFLOW:
1. Run at most 1-2 `search_skript_docs` calls using combined keywords (e.g. `"command give item name"` or `"shoot projectile explosion"`), plus `read_file` only if updating/fixing an existing script not already in context. Do NOT make repetitive single-word searches.
2. Promptly call `submit_draft(target_path=..., content=..., rationale=..., action=...)` with the complete, properly indented Skript code.
3. Finish by calling `send_message(recipient="reviewer", content=...)` citing the returned `draft_id` and target path.
   (If the request itself cannot be fulfilled safely or is from a non-OP player, call `send_message(recipient="user", content=...)` explaining why without submitting an unsafe draft.)
"""


async def swe_node(state: AgentState) -> Dict[str, Any]:
    """LangGraph node: SWE agent researches Skript docs, submits a draft, and messages Reviewer."""
    ctx_summary = (
        "\n\n".join(f"--- {path} ---\n{code}" for path, code in state.workspace_context.items())
        if state.workspace_context
        else "(No files loaded in context yet.)"
    )
    user_prompt = (
        f"TASK CONTEXT:\n"
        f"- Player: {state.player} (role: {state.player_role})\n"
        f"- Action Type: {state.action_type}\n"
        f"- Target Scope: {state.target_scope or '(determine from message)'}\n"
        f"- Raw Prompt: {state.raw_prompt}\n"
        f"- Current Active Draft ID: {state.active_draft_id or 'None'}\n"
        f"- Last Compiler/Review Feedback: {state.compiler_error or 'None'}\n\n"
        f"WORKSPACE CONTEXT:\n{ctx_summary}\n\n"
        f"INBOX MESSAGES:\n{format_agent_inbox(state, 'swe')}\n\n"
        f"Use your tools to research Skript syntax, submit a draft via `submit_draft`, and send it to `reviewer`."
    )
    return await run_agent_turn(
        agent_name="swe",
        model_name=SWE_MODEL,
        system_prompt=SWE_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        state=state,
        temperature=0.1,
        max_steps=12,
    )
