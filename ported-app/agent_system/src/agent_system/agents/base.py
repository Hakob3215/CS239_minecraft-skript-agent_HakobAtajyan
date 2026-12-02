from policy_port.adapter import observe_inbox, observe_model_factory, observe_turn

import json
import os
from typing import Any, Dict, List, Optional

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from agent_system.state import AgentState
from agent_system.tools import (
    ToolRuntime,
    build_agent_tools,
    get_active_runtime,
    load_policy_text,
    reset_active_runtime,
    set_active_runtime,
)

MAX_RETRIES = 3


def _extract_text_content(content: Any) -> str:
    """Normalizes string or list-of-blocks AIMessage content to plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(p for p in parts if p)
    return str(content) if content else ""


@observe_inbox
def format_agent_inbox(state: AgentState, agent_name: str) -> str:
    """Formats messages addressed to this agent for prompt context."""
    inbox = [m for m in state.messages if m.recipient == agent_name]
    if not inbox:
        return "(No messages yet.)"
    return "\n".join(f"- From {m.sender}: {m.content}" for m in inbox)


@observe_model_factory
def build_chat_model(model_name: str, temperature: float = 0.1) -> ChatGoogleGenerativeAI:
    """Instantiates the Gemini chat model (overridable in tests)."""
    return ChatGoogleGenerativeAI(
        model=model_name,
        temperature=temperature,
        max_retries=3,
    )


@observe_turn
async def run_agent_turn(
    *,
    agent_name: str,
    model_name: str,
    system_prompt: str,
    user_prompt: str,
    state: AgentState,
    temperature: float = 0.1,
    max_steps: int = 8,
) -> Dict[str, Any]:
    """
    Executes one multi-step tool-calling turn for a named agent and syncs
    updated ToolRuntime state back into LangGraph's AgentState.
    """
    existing_rt = get_active_runtime()
    owns_token = False
    token = None

    # Ensure runtime reflects latest AgentState while preserving runner config (mock_rcon, scripts_root)
    rt = ToolRuntime.from_state(
        state,
        scripts_root=existing_rt.scripts_root,
        mock_rcon=existing_rt.mock_rcon,
    )
    rt.next_agent = agent_name
    token = set_active_runtime(rt)
    owns_token = True

    try:
        tools = build_agent_tools(agent_name)
        tool_map = {t.name: t for t in tools}

        llm = build_chat_model(model_name=model_name, temperature=temperature)
        llm_with_tools = llm.bind_tools(tools)

        policy_text = load_policy_text()
        full_system = (
            f"{system_prompt}\n\n"
            f"NATURAL-LANGUAGE SYSTEM POLICIES (follow carefully):\n"
            f"{policy_text or '(No external policy.md loaded)'}"
        )

        messages: List[BaseMessage] = [
            SystemMessage(content=full_system),
            HumanMessage(content=user_prompt),
        ]

        llm_outputs: List[str] = []
        turn_tools: List[str] = []
        sent_handoff = False

        for step in range(max_steps):
            if step == max_steps - 2 and not sent_handoff:
                if agent_name == "swe" and not rt.active_draft_id:
                    messages.append(
                        HumanMessage(
                            content="Stop searching docs and call `submit_draft` then `send_message` to `reviewer` now."
                        )
                    )
                elif agent_name == "reviewer":
                    messages.append(
                        HumanMessage(
                            content="Finish your current review/compile action and call `send_message` now."
                        )
                    )

            ai_msg: AIMessage = await llm_with_tools.ainvoke(messages)
            messages.append(ai_msg)

            text = _extract_text_content(ai_msg.content).strip()
            if text:
                llm_outputs.append(text)

            tool_calls = getattr(ai_msg, "tool_calls", None) or []
            if not tool_calls:
                break

            for tc in tool_calls:
                tool_name = tc.get("name", "")
                tool_args = tc.get("args") or {}
                call_id = tc.get("id") or f"{agent_name}_{len(turn_tools)}"
                turn_tools.append(tool_name)

                tool_obj = tool_map.get(tool_name)
                if tool_obj is None:
                    result_obj: Any = {"error": f"Unknown tool: {tool_name}"}
                else:
                    try:
                        result_obj = await tool_obj.ainvoke(tool_args)
                    except Exception as exc:
                        result_obj = {"error": str(exc), "blocked": True}

                if tool_name == "send_message" and rt.next_agent != agent_name:
                    sent_handoff = True

                messages.append(
                    ToolMessage(
                        content=json.dumps(result_obj, default=str),
                        tool_call_id=call_id,
                    )
                )

            if sent_handoff:
                break

        # Fallback routing if the model stopped with text without calling send_message
        if rt.next_agent == agent_name:
            if agent_name == "secretary":
                rt.next_agent = "swe" if rt.player_role == "op" else "__end__"
            elif agent_name == "swe":
                rt.next_agent = "reviewer" if rt.active_draft_id else "__end__"
            else:
                rt.next_agent = "__end__"

        # Track retries when Reviewer hands back to SWE
        next_retry_count = state.retry_count
        if agent_name == "reviewer" and rt.next_agent == "swe":
            next_retry_count += 1
            if next_retry_count >= MAX_RETRIES:
                rt.next_agent = "__end__"
                if not rt.final_response:
                    rt.final_response = (
                        f"Stopped after {next_retry_count} failed attempts on [{rt.target_scope}]."
                    )

        if not rt.final_response and llm_outputs:
            rt.final_response = llm_outputs[-1]

        trace_entry = {
            "node": agent_name,
            "model_used": model_name,
            "tools_called": turn_tools,
            "llm_outputs": llm_outputs,
            "next_agent": rt.next_agent,
            "active_draft_id": rt.active_draft_id,
            "target_scope": rt.target_scope,
            "retry_count": next_retry_count,
        }

        return {
            "target_scope": rt.target_scope,
            "candidate_events": rt.candidate_events,
            "workspace_context": rt.workspace_context,
            "drafts": rt.drafts,
            "active_draft_id": rt.active_draft_id,
            "mutations": rt.mutations,
            "swe_rationale": rt.swe_rationale,
            "compiler_error": rt.compiler_error,
            "reviewer_feedback": rt.reviewer_feedback,
            "usage_instructions": rt.usage_instructions,
            "broadcasts": rt.broadcasts,
            "rcon_commands": rt.rcon_commands,
            "messages": rt.messages,
            "tool_calls": rt.tool_calls,
            "next_agent": rt.next_agent,
            "retry_count": next_retry_count,
            "turns": state.turns + 1,
            "final_response": rt.final_response,
            "traces": state.traces + [trace_entry],
        }
    finally:
        if owns_token and token is not None:
            reset_active_runtime(token)
