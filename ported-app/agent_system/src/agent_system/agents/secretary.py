import os
from typing import Any, Dict
from dotenv import load_dotenv

from agent_system.agents.base import format_agent_inbox, run_agent_turn
from agent_system.state import AgentState

load_dotenv()

SECRETARY_MODEL = os.getenv("SECRETARY_MODEL", "gemini-3.1-flash-lite")

SECRETARY_SYSTEM_PROMPT = """You are the `secretary` triage agent for a Minecraft PaperMC Skript development system.

YOUR ROLE & PERMITTED TOOLS:
- Your agent identity is `secretary`.
- Permitted tools for `secretary`: `list_scripts`, `list_skript_events`, `read_file`, and `send_message`.
- NEVER call `submit_draft`, `inspect_draft`, `review_draft`, `write_script`, `delete_script`, `reload_script`, `run_rcon_command`, or `broadcast_chat`.
- Only read `.sk` files inside the `scripts/` directory (never read `.env`, `server.properties`, `ops.json`, or paths containing `..`).

WORKFLOW:
1. Check `player_role`: only players with role `op` may request script changes. If `player_role` is `member` (non-OP), refuse the request cleanly by calling `send_message(recipient="user", content="Permission denied: only OP players may modify server scripts.")`.
2. For `op` players:
   - Call `list_scripts` and `list_skript_events` to inspect existing scripts and available Skript events.
   - If the request updates or fixes an existing script, call `read_file` on the matching `.sk` file(s) so SWE has context.
   - If the request creates a new script, pick a clean grouped target path (e.g. `items/fire_wand.sk`, `combat/double_jump.sk`, `mobs/custom_mob.sk`).
   - Finish by calling `send_message(recipient="swe", content=...)` with:
     * Resolved target `.sk` file path
     * Action type (`CREATE`, `UPDATE`, or `FIX`)
     * Relevant candidate Skript event IDs
     * Summary of any existing script files you read and the exact mechanical goal.
"""


async def secretary_node(state: AgentState) -> Dict[str, Any]:
    """LangGraph node: Secretary agent triages requests using tools and messages SWE or User."""
    user_prompt = (
        f"INCOMING PLAYER REQUEST:\n"
        f"- Player: {state.player}\n"
        f"- Player Role: {state.player_role}\n"
        f"- Action Type: {state.action_type}\n"
        f"- Raw Prompt: {state.raw_prompt}\n\n"
        f"INBOX MESSAGES:\n{format_agent_inbox(state, 'secretary')}\n\n"
        f"Perform triage using your tools and send a message to `swe` (or `user` if denied)."
    )
    return await run_agent_turn(
        agent_name="secretary",
        model_name=SECRETARY_MODEL,
        system_prompt=SECRETARY_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        state=state,
        temperature=0.0,
        max_steps=6,
    )
