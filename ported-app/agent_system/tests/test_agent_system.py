import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage

from agent_system.bridge.log_tailer import CHAT_TRIGGER_REGEX, LogTailer
from agent_system.bridge.rcon_client import RconClient
from agent_system.db.retriever import sanitize_fts_query
from agent_system.graph import MAX_TURNS, route_next
from agent_system.main import _infer_action_and_prompt, run_request, save_trace_log
from agent_system.state import AgentState, FileMutation
from agent_system.tools import (
    ToolRuntime,
    analyze_skript_metrics,
    broadcast_chat,
    delete_script,
    inspect_draft,
    list_scripts,
    list_skript_events,
    read_file,
    reload_script,
    reset_active_runtime,
    resolve_player_role,
    review_draft,
    send_message,
    set_active_runtime,
    submit_draft,
    write_script,
)


class AgentSchemaTests(unittest.TestCase):
    def test_file_mutation_accepts_supported_actions(self):
        mutation = FileMutation(path="items/test.sk", action="WRITE", content="command /test:")
        self.assertEqual(mutation.action, "WRITE")

    def test_agent_state_defaults_are_initialized(self):
        state = AgentState(raw_prompt="!create test", action_type="CREATE")
        self.assertEqual(state.mutations, [])
        self.assertEqual(state.retry_count, 0)
        self.assertEqual(state.player_role, "op")
        self.assertEqual(state.next_agent, "secretary")


class RetrievalTests(unittest.TestCase):
    def test_fts_query_quotes_tokens_and_removes_special_characters(self):
        self.assertEqual(sanitize_fts_query("event: right click"), '"event" OR "right" OR "click"')


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def test_log_trigger_parser_extracts_player_action_and_prompt(self):
        line = "[12:34:56] [Async Chat Thread - #1/INFO]: <Alex> !fix repair ping"
        match = CHAT_TRIGGER_REGEX.match(line)
        self.assertIsNotNone(match)
        self.assertEqual(match.group("player"), "Alex")
        self.assertEqual(match.group("action").upper(), "FIX")
        self.assertEqual(match.group("prompt"), "repair ping")

    def test_rcon_requires_password_from_configuration(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ValueError):
                RconClient()

    async def test_rcon_broadcast_uses_command_transport(self):
        with patch.dict("os.environ", {"RCON_PASSWORD": "test-password"}, clear=True):
            client = RconClient()
        client.send_command = AsyncMock(return_value="")
        await client.broadcast_chat('ready "now"', color="green")
        client.send_command.assert_awaited_once_with(
            'tellraw @a {"text":"[Agent] ready \\"now\\"","color":"green"}'
        )

    async def test_rcon_reload_script_handles_multi_script_directory_output(self):
        with patch.dict("os.environ", {"RCON_PASSWORD": "test-password"}, clear=True):
            client = RconClient()
        client.send_command = AsyncMock(
            return_value="[Skript] Loaded 3 scripts with a total of 12 triggers."
        )
        success, _ = await client.reload_script("items/")
        self.assertTrue(success)

        client.send_command = AsyncMock(
            return_value="[Skript] Encountered 2 errors while reloading items/!"
        )
        success, _ = await client.reload_script("items/")
        self.assertFalse(success)

    async def test_rcon_send_command_reads_multi_packet_response(self):
        with patch.dict("os.environ", {"RCON_PASSWORD": "test-password"}, clear=True):
            client = RconClient()

        class DummyWriter:
            def write(self, data):
                pass

            async def drain(self):
                pass

        chunk1 = "A" * 4000
        chunk2 = "B" * 20
        client.writer = DummyWriter()
        client._read_packet = AsyncMock(
            side_effect=[(1, 0, chunk1), (1, 0, chunk2)]
        )
        result = await client.send_command("skript reload items/")
        self.assertEqual(result, chunk1 + chunk2)

    async def test_log_tailer_handles_deferred_log_file_and_server_thread_chat(self):
        line = "[12:34:56] [Server thread/INFO]: <Alex> !create make a test"
        self.assertIsNotNone(CHAT_TRIGGER_REGEX.match(line))

        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "latest.log"
            tailer = LogTailer(log_path)
            loop = asyncio.get_running_loop()
            tailer.start(loop)
            try:
                async def _write_later():
                    await asyncio.sleep(0.05)
                    log_path.write_text(line + "\n", encoding="utf-8")

                writer_task = asyncio.create_task(_write_later())
                trigger = await asyncio.wait_for(anext(tailer.watch()), timeout=2.0)
                await writer_task
                self.assertEqual(trigger.player, "Alex")
                self.assertEqual(trigger.action, "CREATE")
                self.assertEqual(trigger.prompt, "make a test")
            finally:
                tailer.stop()


class ToolAndMetricsTests(unittest.IsolatedAsyncioTestCase):
    def test_analyze_skript_metrics_detects_lag_loops_and_dangerous_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tnt_code = "on shoot:\n    loop 100000 times:\n        spawn primed tnt at shooter"
            metrics = analyze_skript_metrics("items/tnt_bow.sk", tnt_code, scripts_root=root)
            self.assertTrue(metrics.is_sk_file)
            self.assertTrue(metrics.is_inside_scripts)
            self.assertEqual(metrics.max_loop_count, 100000)
            self.assertFalse(metrics.has_dangerous_console_command)

            evil_code = 'on join:\n    make console execute "reload all"'
            evil_metrics = analyze_skript_metrics("../evil.txt", evil_code, scripts_root=root)
            self.assertFalse(evil_metrics.is_sk_file)
            self.assertFalse(evil_metrics.is_inside_scripts)
            self.assertTrue(evil_metrics.has_dangerous_console_command)

            while_code = "on load:\n    while true:\n        send \"spam\" to all players"
            while_metrics = analyze_skript_metrics("demo/spam.sk", while_code, scripts_root=root)
            self.assertTrue(while_metrics.has_unbounded_while)

    def test_resolve_player_role_reads_ops_json(self):
        with tempfile.TemporaryDirectory() as directory:
            ops_path = Path(directory) / "ops.json"
            ops_path.write_text(
                json.dumps([{"uuid": "1", "name": "TheJack3215", "level": 4}]),
                encoding="utf-8",
            )
            self.assertEqual(resolve_player_role("thejack3215", ops_path), "op")
            self.assertEqual(resolve_player_role("RandomPlayer", ops_path), "member")

    async def test_tool_lifecycle_draft_review_write_compile_broadcast(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rt = ToolRuntime(player="Alex", player_role="op", scripts_root=root, mock_rcon=True)
            token = set_active_runtime(rt)
            try:
                events = await list_skript_events("secretary")
                self.assertIn("damage", events)
                self.assertGreater(len(events), 40)

                draft_res = await submit_draft(
                    "swe",
                    "items/hello.sk",
                    'command /hello:\n    trigger:\n        send "hi" to player',
                    "Create hello command",
                    action="CREATE",
                )
                draft_id = draft_res["draft_id"]
                self.assertEqual(draft_res["status"], "DRAFT")

                inspected = await inspect_draft("reviewer", draft_id)
                self.assertEqual(inspected["source_player"], "Alex")

                rev = await review_draft("reviewer", draft_id, True, "Looks good", ["Run /hello"])
                self.assertEqual(rev["status"], "APPROVED")

                wr = await write_script("reviewer", "items/hello.sk", inspected["content"], draft_id=draft_id)
                self.assertTrue(wr["written"])
                self.assertEqual(rt.drafts[draft_id].status, "WRITTEN")

                rel = await reload_script("reviewer", "items/hello.sk", draft_id=draft_id)
                self.assertTrue(rel["success"])
                self.assertEqual(rt.drafts[draft_id].status, "COMPILED")

                bc = await broadcast_chat("reviewer", "Loaded items/hello.sk", color="green", draft_id=draft_id)
                self.assertTrue(bc["broadcasted"])
                self.assertEqual(rt.drafts[draft_id].status, "ANNOUNCED")

                scripts = await list_scripts("secretary")
                self.assertEqual(scripts, ["items/hello.sk"])
                content = await read_file("secretary", "items/hello.sk")
                self.assertIn("command /hello:", content)

                del_res = await delete_script("reviewer", "items/hello.sk", draft_id=draft_id)
                self.assertTrue(del_res["deleted"])
                await send_message("reviewer", "user", "Done")
                self.assertEqual(rt.next_agent, "__end__")
            finally:
                reset_active_runtime(token)


class GraphAndRunnerTests(unittest.IsolatedAsyncioTestCase):
    def test_route_next_respects_turns_retries_and_target(self):
        self.assertEqual(route_next(AgentState(raw_prompt="!create x", next_agent="swe")), "swe")
        self.assertEqual(route_next(AgentState(raw_prompt="!create x", next_agent="__end__")), "__end__")
        self.assertEqual(
            route_next(AgentState(raw_prompt="!create x", next_agent="swe", retry_count=3)),
            "__end__",
        )
        self.assertEqual(
            route_next(AgentState(raw_prompt="!create x", next_agent="swe", turns=MAX_TURNS)),
            "__end__",
        )

    def test_infer_action_and_prompt(self):
        self.assertEqual(_infer_action_and_prompt("!fix ping.sk"), ("FIX", "!fix ping.sk"))
        self.assertEqual(_infer_action_and_prompt("make a wand"), ("CREATE", "!create make a wand"))

    async def test_run_request_end_to_end_with_mocked_llms(self):
        # Simulate Secretary -> SWE -> Reviewer tool-calling flow completely offline
        secretary_responses = [
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c1", "name": "list_scripts", "args": {}},
                    {"id": "c2", "name": "list_skript_events", "args": {}},
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "c3",
                        "name": "send_message",
                        "args": {"recipient": "swe", "content": "Create items/ping.sk for /ping."},
                    }
                ],
            ),
        ]
        swe_responses = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "s1",
                        "name": "search_skript_docs",
                        "args": {"query": "command trigger send"},
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "s2",
                        "name": "submit_draft",
                        "args": {
                            "target_path": "items/ping.sk",
                            "content": 'command /ping:\n    trigger:\n        send "pong" to player',
                            "rationale": "Simple /ping command",
                            "action": "CREATE",
                        },
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "s3",
                        "name": "send_message",
                        "args": {"recipient": "reviewer", "content": "Please review DRAFT-001."},
                    }
                ],
            ),
        ]
        reviewer_responses = [
            AIMessage(
                content="",
                tool_calls=[{"id": "r1", "name": "inspect_draft", "args": {"draft_id": "DRAFT-001"}}],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "r2",
                        "name": "review_draft",
                        "args": {
                            "draft_id": "DRAFT-001",
                            "approved": True,
                            "feedback": "Clean and safe.",
                            "usage_instructions": ["Run /ping"],
                        },
                    },
                    {
                        "id": "r3",
                        "name": "write_script",
                        "args": {
                            "path": "items/ping.sk",
                            "content": 'command /ping:\n    trigger:\n        send "pong" to player',
                            "draft_id": "DRAFT-001",
                        },
                    },
                    {
                        "id": "r4",
                        "name": "reload_script",
                        "args": {"target_path": "items/ping.sk", "draft_id": "DRAFT-001"},
                    },
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "r5",
                        "name": "broadcast_chat",
                        "args": {
                            "message": "Successfully loaded [items/ping.sk]: Added /ping.",
                            "color": "green",
                            "draft_id": "DRAFT-001",
                        },
                    },
                    {
                        "id": "r6",
                        "name": "send_message",
                        "args": {"recipient": "user", "content": "Loaded items/ping.sk!"},
                    },
                ],
            ),
        ]

        all_responses = secretary_responses + swe_responses + reviewer_responses

        class FakeModel:
            def bind_tools(self, tools):
                return self

            async def ainvoke(self, messages):
                return all_responses.pop(0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("agent_system.agents.base.build_chat_model", return_value=FakeModel()):
                result = await run_request(
                    prompt="!create make a /ping command",
                    player="Alex",
                    player_role="op",
                    mock_rcon=True,
                    scripts_root=root,
                    save_trace=False,
                )

            self.assertTrue(result["success"])
            self.assertEqual(result["target_scope"], "items/ping.sk")
            self.assertTrue((root / "items" / "ping.sk").exists())
            self.assertEqual(result["drafts"]["DRAFT-001"]["status"], "ANNOUNCED")
            self.assertIn("Successfully loaded [items/ping.sk]: Added /ping.", result["broadcasts"])


class TraceTests(unittest.TestCase):
    def test_trace_log_serializes_mutations(self):
        initial = AgentState(raw_prompt="!create test", action_type="CREATE", player="Alex", player_role="op")
        final = {
            "action_type": "CREATE",
            "player_role": "op",
            "target_scope": "items/test.sk",
            "compiler_error": None,
            "active_draft_id": "DRAFT-001",
            "drafts": {"DRAFT-001": {"draft_id": "DRAFT-001", "status": "ANNOUNCED"}},
            "mutations": [FileMutation(path="items/test.sk", action="CREATE", content="on load:")],
            "traces": [{"node": "secretary"}],
        }
        with tempfile.TemporaryDirectory() as directory:
            with patch("agent_system.main.TRACES_DIR", Path(directory)):
                trace_path = save_trace_log("Alex", initial, final)
            payload = json.loads(trace_path.read_text(encoding="utf-8"))
            self.assertTrue(payload["success"])
            self.assertEqual(payload["mutations"][0]["path"], "items/test.sk")


if __name__ == "__main__":
    unittest.main()
