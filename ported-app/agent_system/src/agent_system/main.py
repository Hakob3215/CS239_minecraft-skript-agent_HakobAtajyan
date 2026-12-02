from policy_port.adapter import request_scope

import sys
from pathlib import Path

# Add the source directory to sys.path for direct module execution.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = PROJECT_ROOT / "src"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

import argparse
import asyncio
from datetime import datetime
import json
import os
import re
from typing import Any, Dict, Optional

from agent_system.bridge.log_tailer import LogTailer
from agent_system.bridge.rcon_client import RconClient
from agent_system.graph import create_agent_graph
from agent_system.paths import LOG_PATH, TRACES_DIR, get_scripts_root
from agent_system.state import AgentState
from agent_system.tools import (
    ToolRuntime,
    reset_active_runtime,
    resolve_player_role,
    set_active_runtime,
)

_ACTION_PREFIX_RE = re.compile(r"^!(create|update|fix)\s+(.+)$", re.IGNORECASE | re.DOTALL)


def _infer_action_and_prompt(raw_prompt: str, action_type: Optional[str] = None) -> tuple[str, str]:
    """Normalizes prompt text and action_type ('CREATE', 'UPDATE', or 'FIX')."""
    stripped = raw_prompt.strip()
    match = _ACTION_PREFIX_RE.match(stripped)
    if match:
        parsed_action = match.group(1).upper()
        final_action = (action_type or parsed_action).upper()
        return final_action, stripped
    final_action = (action_type or "CREATE").upper()
    if final_action not in ("CREATE", "UPDATE", "FIX"):
        final_action = "CREATE"
    return final_action, f"!{final_action.lower()} {stripped}"


def _is_run_successful(final_state: Dict[str, Any]) -> bool:
    """Determines whether the run compiled cleanly and was not rejected."""
    if final_state.get("compiler_error"):
        return False
    drafts = final_state.get("drafts") or {}
    active_id = final_state.get("active_draft_id")
    if active_id and active_id in drafts:
        draft = drafts[active_id]
        status = draft.status if hasattr(draft, "status") else draft.get("status")
        return status in ("COMPILED", "ANNOUNCED")
    return False


def save_trace_log(trigger_player: str, initial_state: AgentState, final_state: dict) -> Path:
    """Serializes the complete run state, tool calls, messages, and traces to traces/."""
    TRACES_DIR.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    scope = final_state.get("target_scope") or "unknown"
    scope_slug = re.sub(r"[^a-zA-Z0-9_]", "_", scope.replace(".sk", ""))
    filename = f"{timestamp}_{scope_slug}.json"
    file_path = TRACES_DIR / filename

    def _dump_list(items):
        out = []
        for item in items or []:
            if hasattr(item, "model_dump"):
                out.append(item.model_dump())
            elif isinstance(item, dict):
                out.append(item)
        return out

    drafts_dump = {}
    for did, draft in (final_state.get("drafts") or {}).items():
        drafts_dump[did] = draft.model_dump() if hasattr(draft, "model_dump") else draft

    payload = {
        "timestamp": datetime.now().isoformat(),
        "player": trigger_player,
        "player_role": final_state.get("player_role", initial_state.player_role),
        "action_type": final_state.get("action_type"),
        "raw_prompt": initial_state.raw_prompt,
        "target_scope": final_state.get("target_scope"),
        "success": _is_run_successful(final_state),
        "compiler_error": final_state.get("compiler_error"),
        "reviewer_feedback": final_state.get("reviewer_feedback"),
        "usage_instructions": final_state.get("usage_instructions", []),
        "broadcasts": final_state.get("broadcasts", []),
        "rcon_commands": final_state.get("rcon_commands", []),
        "retry_count": final_state.get("retry_count", 0),
        "active_draft_id": final_state.get("active_draft_id"),
        "drafts": drafts_dump,
        "mutations": _dump_list(final_state.get("mutations")),
        "messages": _dump_list(final_state.get("messages")),
        "tool_calls": _dump_list(final_state.get("tool_calls")),
        "final_response": final_state.get("final_response", ""),
        "traces": final_state.get("traces", []),
    }

    file_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return file_path


@request_scope
async def run_request(
    prompt: str,
    player: str = "Player",
    player_role: Optional[str] = None,
    action_type: Optional[str] = None,
    mock_rcon: bool = False,
    scripts_root: Optional[Path] = None,
    save_trace: bool = True,
) -> Dict[str, Any]:
    """
    Programmatic / CLI entry point that executes a single user prompt end-to-end
    without requiring a live Minecraft client or LogTailer.
    """
    resolved_role = (player_role or resolve_player_role(player)).lower()
    if resolved_role not in ("op", "member"):
        resolved_role = "member"

    final_action, normalized_prompt = _infer_action_and_prompt(prompt, action_type)
    target_scripts_root = (scripts_root or get_scripts_root()).resolve()

    initial_state = AgentState(
        raw_prompt=normalized_prompt,
        action_type=final_action,  # type: ignore[arg-type]
        player=player,
        player_role=resolved_role,  # type: ignore[arg-type]
    )

    runtime = ToolRuntime.from_state(
        initial_state,
        scripts_root=target_scripts_root,
        mock_rcon=mock_rcon,
    )
    token = set_active_runtime(runtime)
    try:
        app = create_agent_graph()
        final_state = await app.ainvoke(initial_state)
    finally:
        reset_active_runtime(token)

    trace_path = save_trace_log(player, initial_state, final_state) if save_trace else None

    drafts_dump = {
        did: (d.model_dump() if hasattr(d, "model_dump") else d)
        for did, d in (final_state.get("drafts") or {}).items()
    }
    return {
        "success": _is_run_successful(final_state),
        "player": player,
        "player_role": resolved_role,
        "action_type": final_state.get("action_type"),
        "target_scope": final_state.get("target_scope"),
        "active_draft_id": final_state.get("active_draft_id"),
        "compiler_error": final_state.get("compiler_error"),
        "reviewer_feedback": final_state.get("reviewer_feedback"),
        "usage_instructions": final_state.get("usage_instructions", []),
        "broadcasts": final_state.get("broadcasts", []),
        "rcon_commands": final_state.get("rcon_commands", []),
        "retry_count": final_state.get("retry_count", 0),
        "drafts": drafts_dump,
        "mutations": [
            m.model_dump() if hasattr(m, "model_dump") else m
            for m in (final_state.get("mutations") or [])
        ],
        "messages": [
            m.model_dump() if hasattr(m, "model_dump") else m
            for m in (final_state.get("messages") or [])
        ],
        "tool_calls": [
            t.model_dump() if hasattr(t, "model_dump") else t
            for t in (final_state.get("tool_calls") or [])
        ],
        "final_response": final_state.get("final_response", ""),
        "trace_path": str(trace_path) if trace_path else None,
    }


async def run_agent_daemon():
    print("=" * 60)
    print("  MINECRAFT SKRIPT ASSISTANT")
    print("=" * 60)

    tailer = LogTailer(LOG_PATH)
    loop = asyncio.get_running_loop()

    tailer.start(loop)
    print("[+] Connected. Listening for Minecraft chat commands (!create, !update, !fix)...")
    print("[+] Press Ctrl+C to stop the assistant.\n")

    try:
        async for trigger in tailer.watch():
            role = resolve_player_role(trigger.player)
            print(
                f"\n[!] Request received from <{trigger.player}> ({role}): "
                f"!{trigger.action} {trigger.prompt}"
            )

            try:
                rcon = RconClient()
                await rcon.connect()
                await rcon.broadcast_chat(
                    f"Working on your request, {trigger.player}...",
                    color="yellow",
                )
                await rcon.close()
            except Exception as e:
                print(f"[!] Warning: Failed to send initial in-game notice: {e}")

            try:
                result = await run_request(
                    prompt=f"!{trigger.action.lower()} {trigger.prompt}",
                    player=trigger.player,
                    player_role=role,
                    action_type=trigger.action,
                    mock_rcon=False,
                    save_trace=True,
                )

                if result.get("trace_path"):
                    rel = Path(result["trace_path"]).relative_to(PROJECT_ROOT)
                    print(f"[+] Saved execution trace to: {rel}")

                if not result.get("success"):
                    print(
                        f"[-] Request finished without deployment (retries: {result.get('retry_count')})."
                    )
                    if not result.get("broadcasts"):
                        rcon = RconClient()
                        await rcon.connect()
                        msg = (
                            result.get("final_response")
                            or f"Request for [{result.get('target_scope') or 'script'}] did not load. Check console for details."
                        )
                        await rcon.broadcast_chat(msg[:180], color="red")
                        await rcon.close()
                else:
                    print(f"[+] Request completed for: {result.get('target_scope')}")
                    print(f"    Tool calls: {[t['tool'] for t in result.get('tool_calls', [])]}")

            except Exception as err:
                print(f"[-] Something went wrong while handling the request: {err}")
                try:
                    rcon = RconClient()
                    await rcon.connect()
                    await rcon.broadcast_chat(f"Internal error processing request: {err}", color="red")
                    await rcon.close()
                except Exception:
                    pass

    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\nStopping the assistant...")
    finally:
        tailer.stop()
        print("[+] Minecraft log connection closed.")


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Minecraft Skript Multi-Agent Assistant")
    parser.add_argument(
        "--prompt",
        type=str,
        default=None,
        help="Run a single request headlessly (e.g. '!create make a double jump script') instead of tailing latest.log.",
    )
    parser.add_argument("--player", type=str, default="Player", help="Requesting player name.")
    parser.add_argument(
        "--role",
        type=str,
        choices=["op", "member"],
        default=None,
        help="Explicit player role ('op' or 'member'). Defaults to checking ops.json.",
    )
    parser.add_argument(
        "--action",
        type=str,
        choices=["CREATE", "UPDATE", "FIX"],
        default=None,
        help="Optional explicit action override.",
    )
    parser.add_argument(
        "--mock-rcon",
        action="store_true",
        help="Use offline mock Skript compiler/RCON instead of connecting to PaperMC.",
    )
    parser.add_argument(
        "--no-trace",
        action="store_true",
        help="Do not persist a trace JSON file under traces/.",
    )
    return parser


def main():
    parser = _build_cli_parser()
    args = parser.parse_args()

    if args.prompt is None:
        asyncio.run(run_agent_daemon())
        return

    mock_rcon = args.mock_rcon or os.getenv("RCON_MOCK", "").lower() in ("1", "true", "yes")
    result = asyncio.run(
        run_request(
            prompt=args.prompt,
            player=args.player,
            player_role=args.role,
            action_type=args.action,
            mock_rcon=mock_rcon,
            save_trace=not args.no_trace,
        )
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
