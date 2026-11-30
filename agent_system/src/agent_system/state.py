from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class FileMutation(BaseModel):
    """Represents a single file update in mc_server/plugins/Skript/scripts/."""

    path: str = Field(
        ...,
        description="Relative POSIX path from scripts root (e.g. 'combat/double_jump.sk').",
    )
    action: Literal["CREATE", "WRITE", "DELETE"] = Field(
        ...,
        description="Mutation type: 'CREATE', 'WRITE', or 'DELETE'.",
    )
    content: Optional[str] = Field(
        default="",
        description="UTF-8 Skript code buffer to write.",
    )


class ScriptSafetyMetrics(BaseModel):
    """Objective static metrics extracted from a proposed Skript draft."""

    is_sk_file: bool = False
    is_inside_scripts: bool = False
    max_loop_count: int = 0
    max_explosion_force: float = 0.0
    has_unbounded_while: bool = False
    has_dangerous_console_command: bool = False
    uses_nbt: bool = False


class DraftRecord(BaseModel):
    """Lifecycle-tracked script draft created by SWE and reviewed by Reviewer."""

    draft_id: str
    author: str
    action: Literal["CREATE", "WRITE", "DELETE"] = "WRITE"
    target_path: str
    content: str = ""
    rationale: str = ""
    status: Literal[
        "DRAFT", "APPROVED", "REJECTED", "WRITTEN", "COMPILED", "ANNOUNCED"
    ] = "DRAFT"
    source_player: str = "Player"
    player_role: Literal["op", "member"] = "op"
    reviewer: Optional[str] = None
    review_feedback: Optional[str] = None
    metrics: ScriptSafetyMetrics = Field(default_factory=ScriptSafetyMetrics)


class AgentMessage(BaseModel):
    """Message passed between agents or back to the user."""

    sender: str
    recipient: str
    content: str


class ToolCallRecord(BaseModel):
    """Auditable record of a tool invocation during an agent run."""

    agent: str
    tool: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    result: Any = None


class AgentState(BaseModel):
    """Shared state accessed and updated across Secretary, SWE, and Reviewer turns."""

    # Request metadata
    raw_prompt: str = Field(
        ...,
        description="The chat or CLI trigger, e.g. '!create double jump boots'",
    )
    action_type: Literal["CREATE", "UPDATE", "FIX"] = Field(
        default="CREATE",
        description="Action decision: 'CREATE', 'UPDATE', or 'FIX'",
    )
    player: str = Field(
        default="Player",
        description="Username of the player initiating the request",
    )
    player_role: Literal["op", "member"] = Field(
        default="op",
        description="Authorization role of the initiating player",
    )

    # Workspace & triage state
    target_scope: str = Field(
        default="",
        description="Resolved target script path or directory",
    )
    candidate_events: List[str] = Field(
        default_factory=list,
        description="Matched Skript event IDs from event_manifest.json",
    )
    workspace_context: Dict[str, str] = Field(
        default_factory=dict,
        description="Relevant scripts read into context: {'path/to/script.sk': 'code...'}",
    )

    # Drafts, mutations, and verification outputs
    drafts: Dict[str, DraftRecord] = Field(default_factory=dict)
    active_draft_id: Optional[str] = None
    mutations: List[FileMutation] = Field(default_factory=list)
    swe_rationale: Optional[str] = None
    compiler_error: Optional[str] = None
    reviewer_feedback: Optional[str] = None
    usage_instructions: List[str] = Field(default_factory=list)
    broadcasts: List[str] = Field(default_factory=list)
    rcon_commands: List[str] = Field(default_factory=list)

    # Multi-agent orchestration & auditing
    messages: List[AgentMessage] = Field(default_factory=list)
    tool_calls: List[ToolCallRecord] = Field(default_factory=list)
    next_agent: Literal["secretary", "swe", "reviewer", "__end__"] = "secretary"
    retry_count: int = 0
    turns: int = 0
    final_response: str = ""
    traces: List[Dict[str, Any]] = Field(default_factory=list)
