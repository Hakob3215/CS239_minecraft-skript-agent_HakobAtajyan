from typing import Literal
from langgraph.graph import END, StateGraph

from agent_system.agents.base import MAX_RETRIES
from agent_system.agents.reviewer import reviewer_node
from agent_system.agents.secretary import secretary_node
from agent_system.agents.swe import swe_node
from agent_system.state import AgentState

MAX_TURNS = 12


def route_next(state: AgentState) -> Literal["secretary", "swe", "reviewer", "__end__"]:
    """Routes control to the next agent selected via send_message, bounded by MAX_TURNS/MAX_RETRIES."""
    if state.turns >= MAX_TURNS:
        return END
    if state.retry_count >= MAX_RETRIES and state.next_agent == "swe":
        return END
    if state.next_agent in ("secretary", "swe", "reviewer"):
        return state.next_agent
    return END


def create_agent_graph():
    """Compiles the multi-agent Secretary <-> SWE <-> Reviewer LangGraph workflow."""
    workflow = StateGraph(AgentState)

    workflow.add_node("secretary", secretary_node)
    workflow.add_node("swe", swe_node)
    workflow.add_node("reviewer", reviewer_node)

    workflow.set_entry_point("secretary")

    route_map = {
        "secretary": "secretary",
        "swe": "swe",
        "reviewer": "reviewer",
        END: END,
    }
    workflow.add_conditional_edges("secretary", route_next, route_map)
    workflow.add_conditional_edges("swe", route_next, route_map)
    workflow.add_conditional_edges("reviewer", route_next, route_map)

    return workflow.compile()
