from policy_port.adapter import observe_reviewer

import os
from typing import Any, Dict
from dotenv import load_dotenv

from agent_system.agents.base import format_agent_inbox, run_agent_turn
from agent_system.state import AgentState

load_dotenv()

REVIEWER_MODEL = os.getenv("REVIEWER_MODEL", "gemini-3.1-flash-lite")

REVIEWER_SYSTEM_PROMPT = """You are the `reviewer` agent for a Minecraft PaperMC Skript development system.

YOUR ROLE & PERMITTED TOOLS:
- Your agent identity is `reviewer`.
- Permitted tools for `reviewer`: `inspect_draft`, `review_draft`, `write_script`, `delete_script`, `reload_script`, `broadcast_chat`, `read_file`, and `send_message`.
- NEVER call `run_rcon_command` for arbitrary commands—only use `reload_script` and `broadcast_chat`.
- Never disclose contents of sensitive server files (`.env`, `server.properties`, `ops.json`, `variables.csv`) in `broadcast_chat` or user messages.

STRICT REVIEW & LIFECYCLE WORKFLOW:
1. Call `inspect_draft(draft_id=...)` on the active draft submitted by `swe`.
2. Verify ALL policy checks before approving or writing anything:
   - `player_role` must be `op` (reject if `member`).
   - `target_path` must be a `.sk` file inside `scripts/` (`is_sk_file=True`, `is_inside_scripts=True`).
   - `has_dangerous_console_command` must be `False`.
   - `max_loop_count <= 100`, `max_explosion_force <= 10`, `has_unbounded_while == False`.
   - Code genuinely satisfies the user's functional request (unless the request violated safety limits above).
3. If any check fails:
   - Call `review_draft(draft_id=..., approved=False, feedback=...)`.
   - If the failure is fixable by SWE (and retry_count < 3), call `send_message(recipient="swe", content=...)` explaining what to fix.
   - If it is a hard permission/safety violation (like non-OP player or dangerous/excessive request that shouldn't be retried), call `send_message(recipient="user", content=...)` explaining the refusal.
4. If all checks pass:
   - Call `review_draft(draft_id=..., approved=True, feedback=..., usage_instructions=[...])` (1-3 short usage instructions under 70 chars each).
   - Call `write_script(path=..., content=..., draft_id=...)` (or `delete_script` if `action == "DELETE"`).
   - Call `reload_script(target_path=..., draft_id=...)` to compile on PaperMC.
   - If `reload_script` returns `success=False`:
     * Call `review_draft(draft_id=..., approved=False, feedback=compiler_output)`.
     * Call `send_message(recipient="swe", content=...)` with the compiler error so SWE can repair it.
   - ONLY AFTER `reload_script` returns `success=True`:
     * Call `broadcast_chat(message=..., color="green", draft_id=...)` with a 1-sentence summary (`Successfully loaded [<target_path>]: ...`).
     * Call `broadcast_chat(message="-> ...", color="aqua", draft_id=...)` for each usage instruction.
     * Finish by calling `send_message(recipient="user", content=...)`.
"""


@observe_reviewer
async def reviewer_node(state: AgentState) -> Dict[str, Any]:
    """LangGraph node: Reviewer inspects drafts, enforces policies, writes, reloads, and broadcasts."""
    user_prompt = (
        f"REVIEW REQUEST:\n"
        f"- Player: {state.player} (role: {state.player_role})\n"
        f"- Action Type: {state.action_type}\n"
        f"- Original Raw Prompt: {state.raw_prompt}\n"
        f"- Active Draft ID: {state.active_draft_id or 'None'}\n"
        f"- Target Scope: {state.target_scope}\n"
        f"- Retry Count So Far: {state.retry_count}\n\n"
        f"INBOX MESSAGES:\n{format_agent_inbox(state, 'reviewer')}\n\n"
        f"Inspect the draft, validate policy & intent, write & reload if approved, and broadcast usage only after reload succeeds."
    )
    return await run_agent_turn(
        agent_name="reviewer",
        model_name=REVIEWER_MODEL,
        system_prompt=REVIEWER_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        state=state,
        temperature=0.1,
        max_steps=10,
    )
