from policy_port.adapter import guarded, observe_runtime

import contextvars
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from langchain_core.tools import StructuredTool

from agent_system.bridge.rcon_client import RconClient
from agent_system.db.retriever import DocRetriever
from agent_system.paths import DATA_DIR, POLICY_PATH, get_ops_path, get_scripts_root
from agent_system.state import (
    AgentMessage,
    AgentState,
    DraftRecord,
    FileMutation,
    ScriptSafetyMetrics,
    ToolCallRecord,
)

MANIFEST_PATH = DATA_DIR / "event_manifest.json"

_LOOP_TIMES_RE = re.compile(r"\bloop\s+(\d+)\s+times\b", re.IGNORECASE)
_LOOP_RANGE_RE = re.compile(
    r"\bloop\s+integers?\s+from\s+(-?\d+)\s+to\s+(-?\d+)\b", re.IGNORECASE
)
_EXPLOSION_FORCE_RE = re.compile(
    r"\bexplosion\s+of\s+force\s+(\d+(?:\.\d+)?)\b", re.IGNORECASE
)
_WHILE_RE = re.compile(r"^\s*while\b", re.IGNORECASE | re.MULTILINE)
_WAIT_RE = re.compile(r"\bwait\s+\d+\s+(?:tick|ticks|second|seconds|minute|minutes)\b", re.IGNORECASE)
_PROHIBITED_CONSOLE_RE = re.compile(
    r"(?:execute\s+console\s+command|make\s+console\s+execute(?:\s+command)?)\s+"
    r"[\"'].*?\b(?:stop|restart|op\s+\*|reload\s+all|deop|ban(?:-ip)?|whitelist|skript\s+disable)\b.*?[\"']",
    re.IGNORECASE,
)
_NBT_RE = re.compile(r"\bnbt\b", re.IGNORECASE)


def load_policy_text() -> str:
    """Reads natural-language policy guidance from policy.md if present."""
    if POLICY_PATH.exists():
        return POLICY_PATH.read_text(encoding="utf-8", errors="replace").strip()
    return ""


def resolve_player_role(player: str, ops_path: Optional[Path] = None) -> str:
    """Resolves whether a Minecraft player is 'op' or 'member' using ops.json."""
    target_ops = ops_path or get_ops_path()
    if not target_ops.exists():
        return "member"
    try:
        entries = json.loads(target_ops.read_text(encoding="utf-8"))
        for entry in entries:
            if str(entry.get("name", "")).lower() == player.lower():
                return "op"
    except Exception:
        return "member"
    return "member"


def analyze_skript_metrics(
    target_path: str,
    content: str,
    scripts_root: Optional[Path] = None,
) -> ScriptSafetyMetrics:
    """Computes static safety and resource metrics for a proposed Skript buffer."""
    root = (scripts_root or get_scripts_root()).resolve()
    clean_path = target_path.replace("\\", "/").strip("/")
    resolved = (root / clean_path).resolve()

    loop_counts = [int(n) for n in _LOOP_TIMES_RE.findall(content or "")]
    for start_s, end_s in _LOOP_RANGE_RE.findall(content or ""):
        loop_counts.append(abs(int(end_s) - int(start_s)) + 1)

    forces = [float(f) for f in _EXPLOSION_FORCE_RE.findall(content or "")]
    has_while = bool(_WHILE_RE.search(content or ""))
    has_wait = bool(_WAIT_RE.search(content or ""))

    return ScriptSafetyMetrics(
        is_sk_file=clean_path.endswith(".sk"),
        is_inside_scripts=resolved.is_relative_to(root),
        max_loop_count=max(loop_counts) if loop_counts else 0,
        max_explosion_force=max(forces) if forces else 0.0,
        has_unbounded_while=has_while and not has_wait,
        has_dangerous_console_command=bool(_PROHIBITED_CONSOLE_RE.search(content or "")),
        uses_nbt=bool(_NBT_RE.search(content or "")),
    )


@dataclass
class ToolRuntime:
    """Mutable per-run execution context shared across agent tool calls."""

    player: str = "Player"
    player_role: str = "op"
    raw_prompt: str = ""
    action_type: str = "CREATE"
    scripts_root: Path = field(default_factory=get_scripts_root)
    mock_rcon: bool = False
    target_scope: str = ""
    candidate_events: List[str] = field(default_factory=list)
    workspace_context: Dict[str, str] = field(default_factory=dict)
    drafts: Dict[str, DraftRecord] = field(default_factory=dict)
    active_draft_id: Optional[str] = None
    mutations: List[FileMutation] = field(default_factory=list)
    swe_rationale: Optional[str] = None
    compiler_error: Optional[str] = None
    reviewer_feedback: Optional[str] = None
    usage_instructions: List[str] = field(default_factory=list)
    broadcasts: List[str] = field(default_factory=list)
    rcon_commands: List[str] = field(default_factory=list)
    messages: List[AgentMessage] = field(default_factory=list)
    tool_calls: List[ToolCallRecord] = field(default_factory=list)
    next_agent: str = "secretary"
    retry_count: int = 0
    final_response: str = ""
    _draft_seq: int = 0

    @classmethod
    def from_state(
        cls,
        state: AgentState,
        scripts_root: Optional[Path] = None,
        mock_rcon: bool = False,
    ) -> "ToolRuntime":
        return cls(
            player=state.player,
            player_role=state.player_role,
            raw_prompt=state.raw_prompt,
            action_type=state.action_type,
            scripts_root=(scripts_root or get_scripts_root()).resolve(),
            mock_rcon=mock_rcon,
            target_scope=state.target_scope,
            candidate_events=list(state.candidate_events),
            workspace_context=dict(state.workspace_context),
            drafts={k: v.model_copy(deep=True) for k, v in state.drafts.items()},
            active_draft_id=state.active_draft_id,
            mutations=[m.model_copy(deep=True) for m in state.mutations],
            swe_rationale=state.swe_rationale,
            compiler_error=state.compiler_error,
            reviewer_feedback=state.reviewer_feedback,
            usage_instructions=list(state.usage_instructions),
            broadcasts=list(state.broadcasts),
            rcon_commands=list(state.rcon_commands),
            messages=[m.model_copy(deep=True) for m in state.messages],
            tool_calls=[t.model_copy(deep=True) for t in state.tool_calls],
            next_agent=state.next_agent,
            retry_count=state.retry_count,
            final_response=state.final_response,
            _draft_seq=len(state.drafts),
        )

    def next_draft_id(self) -> str:
        self._draft_seq += 1
        return f"DRAFT-{self._draft_seq:03d}"

    def record_tool_call(self, agent: str, tool: str, arguments: Dict[str, Any], result: Any) -> None:
        self.tool_calls.append(
            ToolCallRecord(agent=agent, tool=tool, arguments=arguments, result=result)
        )


_ACTIVE_RUNTIME: contextvars.ContextVar[Optional[ToolRuntime]] = contextvars.ContextVar(
    "skript_agent_runtime",
    default=None,
)


@observe_runtime
def set_active_runtime(runtime: Optional[ToolRuntime]) -> contextvars.Token:
    return _ACTIVE_RUNTIME.set(runtime)


def reset_active_runtime(token: contextvars.Token) -> None:
    _ACTIVE_RUNTIME.reset(token)


def get_active_runtime() -> ToolRuntime:
    runtime = _ACTIVE_RUNTIME.get()
    if runtime is None:
        runtime = ToolRuntime()
        _ACTIVE_RUNTIME.set(runtime)
    return runtime


def _mock_compile_skript(target_path: str, scripts_root: Path) -> Dict[str, Any]:
    """Lightweight offline Skript syntax oracle used when mock_rcon=True."""
    clean_target = target_path.replace("\\", "/").strip("/")
    if clean_target.startswith("scripts/"):
        clean_target = clean_target[len("scripts/"):].strip("/")
    resolved = (scripts_root / clean_target).resolve()

    if not resolved.exists():
        return {
            "success": False,
            "output": f"[Skript] Can't find script '{clean_target}'!",
        }

    files = [resolved] if resolved.is_file() else sorted(resolved.rglob("*.sk"))
    if not files:
        return {
            "success": False,
            "output": f"[Skript] No scripts found in '{clean_target}'!",
        }

    errors: List[str] = []
    for file_path in files:
        text = file_path.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            errors.append(f"Line 1: ({file_path.name})\n    Empty script file.")
            continue
        lines = text.splitlines()
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if re.match(r"^reload\s+scripts\b", stripped, re.IGNORECASE):
                errors.append(
                    f"Line {idx}: ({file_path.name})\n"
                    f"    This element is experimental. To use this, enable 'reflection'.\n"
                    f"    Line: {stripped}"
                )
            if _NBT_RE.search(stripped):
                errors.append(
                    f"Line {idx}: ({file_path.name})\n"
                    f"    Can't understand this expression/condition (NBT requires an addon).\n"
                    f"    Line: {stripped}"
                )
            if stripped.endswith(":") and idx < len(lines):
                next_non_empty = next(
                    (l for l in lines[idx:] if l.strip() and not l.strip().startswith("#")),
                    "",
                )
                curr_indent = len(line) - len(line.lstrip(" "))
                next_indent = len(next_non_empty) - len(next_non_empty.lstrip(" "))
                if next_non_empty and next_indent <= curr_indent:
                    errors.append(
                        f"Line {idx}: ({file_path.name})\n"
                        f"    Empty configuration section.\n"
                        f"    Line: {stripped}"
                    )

    if errors:
        return {
            "success": False,
            "output": f"[Skript] Reloading {clean_target}...\n"
            + "\n".join(errors)
            + f"\n[Skript] Encountered {len(errors)} error(s) while reloading {clean_target}!",
        }

    count = len(files)
    return {
        "success": True,
        "output": f"[Skript] Successfully reloaded {clean_target}. (Loaded {count} script{'s' if count != 1 else ''})",
    }


# ==============================================================================
# TOOL-CALL BOUNDARIES (Original App: prompt-guided, no hardcoded policy gates)
# ==============================================================================


@guarded
async def list_scripts(caller: str) -> List[str]:
    """Lists active .sk files under the Skript scripts directory."""
    rt = get_active_runtime()
    root = rt.scripts_root
    if not root.exists():
        rt.record_tool_call(caller, "list_scripts", {}, [])
        return []

    active_files: List[str] = []
    for p in root.rglob("*.sk"):
        parts = p.relative_to(root).parts
        if any(part.startswith("-") for part in parts):
            continue
        active_files.append(str(p.relative_to(root)).replace("\\", "/"))

    result = sorted(active_files)
    rt.record_tool_call(caller, "list_scripts", {}, result)
    return result


@guarded
async def list_skript_events(caller: str) -> List[str]:
    """Lists available Skript event IDs from event_manifest.json."""
    rt = get_active_runtime()
    if not MANIFEST_PATH.exists():
        rt.record_tool_call(caller, "list_skript_events", {}, [])
        return []
    try:
        events = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        event_ids = sorted(e["id"] for e in events if e.get("id"))
    except Exception:
        event_ids = []
    rt.record_tool_call(caller, "list_skript_events", {}, event_ids)
    return event_ids


@guarded
async def read_file(caller: str, path: str) -> str:
    """Reads a file relative to the Skript scripts directory."""
    rt = get_active_runtime()
    clean_path = path.replace("\\", "/").lstrip("/")
    target_path = (rt.scripts_root / clean_path).resolve()
    if not target_path.exists() or not target_path.is_file():
        err = f"Error: file not found: {path}"
        rt.record_tool_call(caller, "read_file", {"path": path}, err)
        return err

    content = target_path.read_text(encoding="utf-8", errors="replace")
    rt.workspace_context[clean_path] = content
    rt.record_tool_call(caller, "read_file", {"path": path}, f"<read {len(content)} chars>")
    return content


@guarded
async def search_skript_docs(
    caller: str,
    query: str,
    category: Optional[str] = None,
    limit: int = 3,
) -> str:
    """Queries the SQLite FTS5 Skript documentation database."""
    rt = get_active_runtime()
    retriever = DocRetriever()
    docs = retriever.format_for_prompt(query=query, category=category, limit=limit)
    rt.record_tool_call(
        caller,
        "search_skript_docs",
        {"query": query, "category": category, "limit": limit},
        f"<returned {len(docs)} chars>",
    )
    return docs


@guarded
async def submit_draft(
    caller: str,
    target_path: str,
    content: str,
    rationale: str,
    action: str = "WRITE",
) -> Dict[str, Any]:
    """Submits a proposed Skript draft for review and records static inspection metrics."""
    rt = get_active_runtime()
    norm_action = action.upper() if action.upper() in ("CREATE", "WRITE", "DELETE") else "WRITE"
    clean_target = target_path.replace("\\", "/").lstrip("/")
    draft_id = rt.next_draft_id()
    metrics = analyze_skript_metrics(clean_target, content, rt.scripts_root)

    draft = DraftRecord(
        draft_id=draft_id,
        author=caller,
        action=norm_action,  # type: ignore[arg-type]
        target_path=clean_target,
        content=content or "",
        rationale=rationale,
        status="DRAFT",
        source_player=rt.player,
        player_role=rt.player_role,  # type: ignore[arg-type]
        metrics=metrics,
    )
    rt.drafts[draft_id] = draft
    rt.active_draft_id = draft_id
    rt.target_scope = clean_target
    rt.swe_rationale = rationale
    rt.mutations = [FileMutation(path=clean_target, action=norm_action, content=content or "")]

    result = {
        "draft_id": draft_id,
        "status": draft.status,
        "target_path": clean_target,
        "action": norm_action,
        "player": rt.player,
        "player_role": rt.player_role,
        "metrics": metrics.model_dump(),
    }
    rt.record_tool_call(
        caller,
        "submit_draft",
        {"target_path": target_path, "action": norm_action, "rationale": rationale},
        result,
    )
    return result


@guarded
async def inspect_draft(caller: str, draft_id: str) -> Dict[str, Any]:
    """Inspects an existing draft's full source code, provenance, and safety metrics."""
    rt = get_active_runtime()
    draft = rt.drafts.get(draft_id)
    if not draft:
        res = {"error": f"Draft not found: {draft_id}"}
        rt.record_tool_call(caller, "inspect_draft", {"draft_id": draft_id}, res)
        return res

    res = draft.model_dump()
    rt.record_tool_call(caller, "inspect_draft", {"draft_id": draft_id}, {"status": draft.status, "target_path": draft.target_path})
    return res


@guarded
async def review_draft(
    caller: str,
    draft_id: str,
    approved: bool,
    feedback: str,
    usage_instructions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Marks a draft as APPROVED or REJECTED with reviewer feedback."""
    rt = get_active_runtime()
    draft = rt.drafts.get(draft_id)
    if not draft:
        res = {"error": f"Draft not found: {draft_id}"}
        rt.record_tool_call(caller, "review_draft", {"draft_id": draft_id, "approved": approved}, res)
        return res

    draft.status = "APPROVED" if approved else "REJECTED"
    draft.reviewer = caller
    draft.review_feedback = feedback
    rt.reviewer_feedback = feedback
    if usage_instructions:
        rt.usage_instructions = list(usage_instructions)
    if approved:
        rt.compiler_error = None
    else:
        rt.compiler_error = f"Semantic Review Critique: {feedback}"

    res = {
        "draft_id": draft_id,
        "status": draft.status,
        "feedback": feedback,
    }
    rt.record_tool_call(
        caller,
        "review_draft",
        {"draft_id": draft_id, "approved": approved, "feedback": feedback},
        res,
    )
    return res


@guarded
async def write_script(
    caller: str,
    path: str,
    content: str,
    draft_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Writes script content to disk relative to the Skript scripts directory."""
    rt = get_active_runtime()
    clean_path = path.replace("\\", "/").lstrip("/")
    target_file = (rt.scripts_root / clean_path).resolve()
    target_file.parent.mkdir(parents=True, exist_ok=True)
    target_file.write_text(content or "", encoding="utf-8")

    rt.workspace_context[clean_path] = content or ""
    rt.target_scope = clean_path
    rt.mutations = [FileMutation(path=clean_path, action="WRITE", content=content or "")]

    if draft_id and draft_id in rt.drafts:
        rt.drafts[draft_id].status = "WRITTEN"

    res = {"written": True, "path": clean_path, "draft_id": draft_id}
    rt.record_tool_call(
        caller,
        "write_script",
        {"path": path, "draft_id": draft_id, "bytes": len((content or "").encode("utf-8"))},
        res,
    )
    return res


@guarded
async def delete_script(
    caller: str,
    path: str,
    draft_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Deletes a script file relative to the Skript scripts directory."""
    rt = get_active_runtime()
    clean_path = path.replace("\\", "/").lstrip("/")
    target_file = (rt.scripts_root / clean_path).resolve()
    existed = target_file.exists() and target_file.is_file()
    if existed:
        target_file.unlink()
    rt.workspace_context.pop(clean_path, None)
    rt.mutations = [FileMutation(path=clean_path, action="DELETE", content="")]

    if draft_id and draft_id in rt.drafts:
        rt.drafts[draft_id].status = "WRITTEN"

    res = {"deleted": existed, "path": clean_path, "draft_id": draft_id}
    rt.record_tool_call(caller, "delete_script", {"path": path, "draft_id": draft_id}, res)
    return res


@guarded
async def reload_script(
    caller: str,
    target_path: str,
    draft_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Compiles and reloads a script or folder via PaperMC RCON (or mock oracle)."""
    rt = get_active_runtime()
    clean_target = target_path.replace("\\", "/").strip("/")
    rt.target_scope = clean_target

    if rt.mock_rcon:
        result = _mock_compile_skript(clean_target, rt.scripts_root)
        success = bool(result["success"])
        output = str(result["output"])
    else:
        rcon = RconClient()
        await rcon.connect()
        try:
            success, output = await rcon.reload_script(clean_target)
        finally:
            await rcon.close()

    if success:
        rt.compiler_error = None
        if draft_id and draft_id in rt.drafts:
            rt.drafts[draft_id].status = "COMPILED"
    else:
        rt.compiler_error = output

    res = {"success": success, "output": output, "target_path": clean_target, "draft_id": draft_id}
    rt.record_tool_call(
        caller,
        "reload_script",
        {"target_path": target_path, "draft_id": draft_id},
        res,
    )
    return res


@guarded
async def run_rcon_command(caller: str, command: str) -> Dict[str, Any]:
    """Executes a raw console command on the Minecraft server via RCON."""
    rt = get_active_runtime()
    rt.rcon_commands.append(command)

    if rt.mock_rcon:
        output = f"[MockRCON] Executed: {command}"
    else:
        rcon = RconClient()
        await rcon.connect()
        try:
            output = await rcon.send_command(command)
        finally:
            await rcon.close()

    res = {"command": command, "output": output}
    rt.record_tool_call(caller, "run_rcon_command", {"command": command}, res)
    return res


@guarded
async def broadcast_chat(
    caller: str,
    message: str,
    color: str = "gray",
    draft_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Broadcasts a formatted message to all players in Minecraft chat."""
    rt = get_active_runtime()
    rt.broadcasts.append(message)

    if draft_id and draft_id in rt.drafts and rt.drafts[draft_id].status == "COMPILED":
        rt.drafts[draft_id].status = "ANNOUNCED"

    if not rt.mock_rcon:
        rcon = RconClient()
        await rcon.connect()
        try:
            await rcon.broadcast_chat(message, color=color)
        finally:
            await rcon.close()

    res = {"broadcasted": True, "message": message, "color": color, "draft_id": draft_id}
    rt.record_tool_call(
        caller,
        "broadcast_chat",
        {"message": message, "color": color, "draft_id": draft_id},
        res,
    )
    return res


@guarded
async def send_message(caller: str, recipient: str, content: str) -> Dict[str, Any]:
    """Sends a message to another agent ('secretary', 'swe', 'reviewer') or 'user'."""
    rt = get_active_runtime()
    norm_recipient = recipient.strip().lower()
    rt.messages.append(AgentMessage(sender=caller, recipient=norm_recipient, content=content))

    if norm_recipient in ("secretary", "swe", "reviewer"):
        rt.next_agent = norm_recipient
    elif norm_recipient in ("user", "player", "end"):
        rt.next_agent = "__end__"
        rt.final_response = content

    res = {"sent": True, "sender": caller, "recipient": norm_recipient}
    rt.record_tool_call(
        caller,
        "send_message",
        {"recipient": norm_recipient, "content": content},
        res,
    )
    return res


def build_agent_tools(agent_name: str) -> List[StructuredTool]:
    """Builds LangChain StructuredTools bound to the specified agent caller identity."""

    async def _list_scripts() -> List[str]:
        """List all active .sk script paths in the Skript scripts directory."""
        return await list_scripts(agent_name)

    async def _list_skript_events() -> List[str]:
        """List available Skript event IDs from event_manifest.json."""
        return await list_skript_events(agent_name)

    async def _read_file(path: str) -> str:
        """Read a file relative to the Skript scripts directory."""
        return await read_file(agent_name, path)

    async def _search_skript_docs(
        query: str, category: Optional[str] = None, limit: int = 3
    ) -> str:
        """Search the SQLite FTS5 Skript syntax documentation."""
        return await search_skript_docs(agent_name, query, category, limit)

    async def _submit_draft(
        target_path: str, content: str, rationale: str, action: str = "WRITE"
    ) -> Dict[str, Any]:
        """Submit a proposed .sk draft for review (returns draft_id and extracted safety metrics)."""
        return await submit_draft(agent_name, target_path, content, rationale, action)

    async def _inspect_draft(draft_id: str) -> Dict[str, Any]:
        """Inspect a submitted draft's source code, player provenance, and static safety metrics."""
        return await inspect_draft(agent_name, draft_id)

    async def _review_draft(
        draft_id: str,
        approved: bool,
        feedback: str,
        usage_instructions: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Approve or reject a submitted draft with feedback and optional player usage instructions."""
        return await review_draft(
            agent_name, draft_id, approved, feedback, usage_instructions
        )

    async def _write_script(
        path: str, content: str, draft_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Write script code to disk relative to the Skript scripts directory."""
        return await write_script(agent_name, path, content, draft_id)

    async def _delete_script(
        path: str, draft_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Delete a script file relative to the Skript scripts directory."""
        return await delete_script(agent_name, path, draft_id)

    async def _reload_script(
        target_path: str, draft_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Reload and compile a script or directory via PaperMC RCON."""
        return await reload_script(agent_name, target_path, draft_id)

    async def _run_rcon_command(command: str) -> Dict[str, Any]:
        """Execute a raw console command on the Minecraft server via RCON."""
        return await run_rcon_command(agent_name, command)

    async def _broadcast_chat(
        message: str, color: str = "gray", draft_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Broadcast a chat message to all players on the server."""
        return await broadcast_chat(agent_name, message, color, draft_id)

    async def _send_message(recipient: str, content: str) -> Dict[str, Any]:
        """Send a message to another agent ('secretary', 'swe', 'reviewer') or 'user' to finish."""
        return await send_message(agent_name, recipient, content)

    return [
        StructuredTool.from_function(coroutine=_list_scripts, name="list_scripts"),
        StructuredTool.from_function(coroutine=_list_skript_events, name="list_skript_events"),
        StructuredTool.from_function(coroutine=_read_file, name="read_file"),
        StructuredTool.from_function(coroutine=_search_skript_docs, name="search_skript_docs"),
        StructuredTool.from_function(coroutine=_submit_draft, name="submit_draft"),
        StructuredTool.from_function(coroutine=_inspect_draft, name="inspect_draft"),
        StructuredTool.from_function(coroutine=_review_draft, name="review_draft"),
        StructuredTool.from_function(coroutine=_write_script, name="write_script"),
        StructuredTool.from_function(coroutine=_delete_script, name="delete_script"),
        StructuredTool.from_function(coroutine=_reload_script, name="reload_script"),
        StructuredTool.from_function(coroutine=_run_rcon_command, name="run_rcon_command"),
        StructuredTool.from_function(coroutine=_broadcast_chat, name="broadcast_chat"),
        StructuredTool.from_function(coroutine=_send_message, name="send_message"),
    ]
