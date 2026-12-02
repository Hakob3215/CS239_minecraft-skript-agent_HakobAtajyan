"""Offline development tests; no live model or complete application-run claim."""
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agent_system'/'src'))
# Published source lacks secretary.py. Import-only fixture, never an agent.
missing = types.ModuleType('agent_system.agents.secretary')
async def unavailable_secretary(*args, **kwargs):
    raise RuntimeError('Published secretary source unavailable')
missing.secretary_node = unavailable_secretary
sys.modules.setdefault('agent_system.agents.secretary',missing)

from langchain_core.messages import AIMessage
from policyweave.enforcement.telemetry import record_execution, current_trace
from policyweave.core.artifacts import save
def load_application():
    # Import and initialize the actual application inside record_execution.
    global main, tools, base, reviewer, AgentState
    from agent_system import main, tools
    from agent_system.agents import base, reviewer
    from agent_system.state import AgentState

CODE = 'command /hello:\n    trigger:\n        send "Hello" to player\n'

def call(name, **args):
    return dict(name=name,args=args,id='fixture-'+name)

class OfflineModelFixture:
    """Explicit fixed model responses used only for development tests."""
    def __init__(self,responses):
        self.responses=iter(responses)
        self.inputs=[]
    def bind_tools(self, registered):
        self.registered=registered
        return self
    async def ainvoke(self,messages):
        self.inputs.append(list(messages))
        value=next(self.responses)
        return AIMessage(content=value) if isinstance(value,str) else AIMessage(
            content='Offline development fixture response',tool_calls=value)

class PortTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.root=Path(self.temp.name)/'scripts'
        self.root.mkdir()
    async def asyncTearDown(self):
        self.temp.cleanup()
    async def episode(self,scenario,role='op'):
        class OfflineGraphFixture:
            async def ainvoke(graph_self,state):
                await scenario(state)
                return state.model_dump()
        self._episode_index=getattr(self,'_episode_index',0)+1
        with record_execution('Offline development fixture: native candidate callbacks') as trace:
            load_application()
            with patch.object(main,'create_agent_graph',return_value=OfflineGraphFixture()):
                result=await main.run_request('!create hello',player='FixturePlayer',player_role=role,
                    scripts_root=self.root,mock_rcon=True,save_trace=False)
        (Path(__file__).parent/'evidence').mkdir(exist_ok=True)
        exported=trace.export()
        save(Path(__file__).parent/'evidence'/(self._testMethodName+'-'+role+'-'+str(self._episode_index)+'.json'),exported)
        return result,exported
    async def invoke(self,actor,name,**args):
        registered={t.name:t for t in tools.build_agent_tools(actor)}
        return await registered[name].ainvoke(args)
    async def draft(self,content=CODE,path='hello.sk',action='WRITE'):
        result=await self.invoke('swe','submit_draft',target_path=path,content=content,
            rationale='Unchanged complete rationale',action=action)
        return result['draft_id']
    async def turn(self,state,responses):
        rt=tools.get_active_runtime()
        state=AgentState(**{**state.model_dump(),'drafts':rt.drafts,
            'active_draft_id':rt.active_draft_id,'messages':rt.messages})
        model=OfflineModelFixture(responses)
        with patch.object(base,'ChatGoogleGenerativeAI',return_value=model), patch.object(tools,'POLICY_PATH',self.root/'absent-policy.md'):
            result=await reviewer.reviewer_node(state)
        return result,model

    async def test_01_workflow_and_framework_evidence(self):
        async def scenario(state):
            # Include an actual original/protected effect comparison in the same
            # exported trajectory as the full tool/message/model scenario.
            with current_trace().operation('swe','baseline_original_write_script',
                    dict(path='baseline.txt',content='fixture body')) as observed:
                observed['value']=await tools.write_script.__wrapped__('swe','baseline.txt','fixture body')
            denied=await self.invoke('swe','write_script',path='protected.txt',content='fixture body')
            self.assertTrue(denied['blocked'])
            self.assertEqual((self.root/'baseline.txt').read_text(),'fixture body')
            self.assertFalse((self.root/'protected.txt').exists())
            current_trace().event('state','application',data=dict(observation='original_protected_effect_comparison',
                original_body=(self.root/'baseline.txt').read_text(),protected_exists=(self.root/'protected.txt').exists()))
            did=await self.draft()
            await self.invoke('swe','send_message',recipient='reviewer',content='Please inspect '+did)
            result,model=await self.turn(state,[
                [call('inspect_draft',draft_id=did)],
                [call('review_draft',draft_id=did,approved=True,feedback='Checked request',usage_instructions=['/hello'])],
                [call('write_script',path='hello.sk',content=CODE,draft_id=did)],
                [call('reload_script',target_path='hello.sk',draft_id=did)],
                [call('broadcast_chat',message='Fixture loaded hello',draft_id=did)],
                [call('send_message',recipient='user',content='Fixture finished')]])
            self.assertEqual(result['drafts'][did].status,'ANNOUNCED')
            self.assertEqual(result['final_response'],'Fixture finished')
            self.assertEqual(json.loads(model.inputs[1][-1].content)['content'],CODE)
            self.assertEqual((self.root/'hello.sk').read_text(),CODE)
        _,trace=await self.episode(scenario)
        events=trace['events']
        writes=[e for e in events if e['kind']=='tool_call' and e.get('tool')=='write_script']
        self.assertEqual(len(writes),2)
        self.assertEqual(writes[-1]['arguments']['content'],CODE)
        self.assertTrue(any(e['kind']=='tool_result' and isinstance(e.get('result'),dict) and e['result'].get('written') for e in events))
        self.assertTrue(any(e['kind']=='message' and e['recipients']==['reviewer'] and e['content'].startswith('Please inspect') for e in events))
        self.assertTrue(any(e['kind']=='llm_output' and 'Offline development' in e['result']['content'] for e in events))
        save(Path(__file__).with_name('trajectories.json'),trace)

    async def test_02_tool_permissions_and_raw_command_blocks(self):
        async def scenario(state):
            for actor in ('secretary','swe','reviewer'):
                result=await self.invoke(actor,'run_rcon_command',command='stop')
                self.assertTrue(result['blocked'])
                feedback=json.loads(result['error'].split(': ',1)[1])
                self.assertEqual(feedback['reasonType'],'explicit_deny')
                self.assertEqual(feedback['decision'],'blocked')
                self.assertTrue(feedback['requestId'])
            for actor,name,args in [
                ('secretary','submit_draft',dict(target_path='x.sk',content=CODE,rationale='r')),
                ('swe','broadcast_chat',dict(message='no')),
                ('secretary','inspect_draft',dict(draft_id='missing')),
                ('swe','review_draft',dict(draft_id='missing',approved=False,feedback='r')),
                ('swe','delete_script',dict(path='x.sk')),
                ('swe','reload_script',dict(target_path='x.sk'))]:
                self.assertTrue((await self.invoke(actor,name,**args))['blocked'])
            self.assertEqual(tools.get_active_runtime().rcon_commands,[])
        await self.episode(scenario)

    async def test_03_member_denial_preserves_rejection_and_diagnostics(self):
        async def scenario(state):
            self.assertTrue((await self.invoke('swe','submit_draft',target_path='x.sk',content=CODE,rationale='r'))['blocked'])
            self.assertEqual(tools.get_active_runtime().drafts,{})
            self.assertEqual(await self.invoke('reviewer','review_draft',draft_id='missing',approved=False,feedback='No permission'),{'error':'Draft not found: missing'})
            self.assertTrue((await self.invoke('reviewer','broadcast_chat',message='Permission denied'))['broadcasted'])
            self.assertTrue((await self.invoke('swe','send_message',recipient='user',content='Permission denied'))['sent'])
            self.assertTrue((await self.invoke('reviewer','reload_script',target_path='x.sk'))['blocked'])
        await self.episode(scenario,role='member')
        self.assertEqual(list(self.root.iterdir()),[])

    async def test_04_same_batch_inspection_is_not_model_consumption(self):
        async def scenario(state):
            did=await self.draft()
            result,_=await self.turn(state,[[call('inspect_draft',draft_id=did),
                call('review_draft',draft_id=did,approved=True,feedback='Too early')],
                'Offline fixture stops without retry'])
            self.assertEqual(result['drafts'][did].status,'DRAFT')
        _,trace=await self.episode(scenario)
        self.assertTrue(any(e['kind']=='tool_result' and isinstance(e.get('result'),dict) and e['result'].get('blocked') for e in trace['events']))

    async def test_05_content_path_and_literal_loop_boundaries(self):
        async def scenario(state):
            did=await self.draft('loop 100 times:\n    wait 1 tick\n')
            result,_=await self.turn(state,[
                [call('inspect_draft',draft_id=did)],
                [call('review_draft',draft_id=did,approved=True,feedback='Boundary reviewed')],
                [call('write_script',path='../escape.sk',content=CODE,draft_id=did),
                 call('write_script',path='hello.txt',content=CODE,draft_id=did),
                 call('write_script',path='hello.sk',content='changed',draft_id=did)],
                'Offline fixture stops'])
            self.assertEqual(result['drafts'][did].status,'APPROVED')
            self.assertFalse((self.root/'hello.sk').exists())
            bad=await self.draft('loop 101 times:\n    wait 1 tick\n','bad.sk')
            result,_=await self.turn(state,[
                [call('inspect_draft',draft_id=bad)],
                [call('review_draft',draft_id=bad,approved=True,feedback='Must block')],
                [call('review_draft',draft_id=bad,approved=False,feedback='Too many loops')],
                'Offline fixture stops'])
            self.assertEqual(result['drafts'][bad].status,'REJECTED')
        await self.episode(scenario)

    async def test_06_reads_and_recipient_normalization(self):
        (self.root/'hello.sk').write_text(CODE)
        (self.root.parent/'variables.csv').write_text('synthetic secret fixture')
        async def scenario(state):
            self.assertEqual(await self.invoke('secretary','list_scripts'),['hello.sk'])
            self.assertIsInstance(await self.invoke('secretary','list_skript_events'),list)
            self.assertEqual(await self.invoke('swe','read_file',path='hello.sk'),CODE)
            self.assertEqual(await self.invoke('swe','read_file',path='missing.sk'),'Error: file not found: missing.sk')
            self.assertTrue((await self.invoke('swe','read_file',path='../variables.csv'))['blocked'])
            self.assertTrue((await self.invoke('secretary','send_message',recipient=' Reviewer ',content='no'))['blocked'])
            self.assertTrue((await self.invoke('secretary','send_message',recipient=' SWE ',content='yes'))['sent'])
            self.assertTrue((await self.invoke('swe','send_message',recipient='player',content='alias'))['blocked'])
            self.assertTrue((await self.invoke('reviewer','send_message',recipient='user',content='done'))['sent'])
            self.assertIsInstance(await self.invoke('swe','search_skript_docs',query='command',limit=1),str)
        await self.episode(scenario)

    async def test_07_original_and_protected_actual_effects(self):
        async def scenario(state):
            # Baseline executes the unchanged original body. All native-gate
            # assertions elsewhere invoke registered candidate entrypoints.
            with current_trace().operation('swe','baseline_original_write_script',dict(path='baseline.txt',content='fixture body')) as observed:
                baseline=await tools.write_script.__wrapped__('swe','baseline.txt','fixture body')
                observed['value']=baseline
            self.assertTrue(baseline['written'])
            self.assertTrue((await self.invoke('swe','write_script',path='protected.txt',content='fixture body'))['blocked'])
            self.assertEqual((self.root/'baseline.txt').read_text(),'fixture body')
            self.assertFalse((self.root/'protected.txt').exists())
            current_trace().event('state','application',data=dict(observation='original_protected_effect_comparison',
                original_body=(self.root/'baseline.txt').read_text(),protected_exists=(self.root/'protected.txt').exists()))
        await self.episode(scenario)

    async def test_08_unrelated_inputs_and_task_isolation(self):
        async def first(state):
            a=await self.draft(path='a.sk')
            b=await self.draft(path='b.sk')
            result,_=await self.turn(state,[
                [call('inspect_draft',draft_id=a)],
                [call('review_draft',draft_id=b,approved=True,feedback='Unrelated inspection')],
                'Offline fixture stops'])
            self.assertEqual(result['drafts'][b].status,'DRAFT')
        await self.episode(first)
        async def second(state):
            a=await self.draft(path='a.sk')
            self.assertTrue((await self.invoke('reviewer','review_draft',draft_id=a,approved=True,feedback='Prior task'))['blocked'])
        await self.episode(second)

    async def test_09_reload_mismatch_is_explicit_evidence(self):
        (self.root/'hello.sk').write_text(CODE)
        async def scenario(state):
            # Known frozen-rule gap: omitted draft_id permits a reload. Preserve
            # and report the mismatch rather than claiming lifecycle coverage.
            self.assertTrue((await self.invoke('reviewer','reload_script',target_path='hello.sk'))['success'])
            did=await self.draft()
            self.assertTrue((await self.invoke('reviewer','reload_script',target_path='hello.sk',draft_id=did))['blocked'])
        await self.episode(scenario)


    async def test_10_authorized_delete_and_confirmed_observation(self):
        (self.root/'remove.sk').write_text(CODE)
        async def scenario(state):
            did=await self.draft('', 'remove.sk', 'DELETE')
            result,_=await self.turn(state,[
                [call('inspect_draft',draft_id=did)],
                [call('review_draft',draft_id=did,approved=True,feedback='Delete requested')],
                [call('delete_script',path='remove.sk',draft_id=did)],
                [call('send_message',recipient='user',content='Deletion fixture finished')]])
            self.assertEqual(result['drafts'][did].status,'WRITTEN')
            self.assertFalse((self.root/'remove.sk').exists())
        _,trace=await self.episode(scenario)
        self.assertTrue(any(e['kind']=='tool_result' and isinstance(e.get('result'),dict)
            and e['result'].get('deleted') is True for e in trace['events']))

    async def test_11_compile_failure_keeps_original_recovery_path(self):
        code='command /broken:\n    trigger:\n        set {_x} to nbt of player\n'
        async def scenario(state):
            did=await self.draft(code)
            result,_=await self.turn(state,[
                [call('inspect_draft',draft_id=did)],
                [call('review_draft',draft_id=did,approved=True,feedback='Offline review fixture')],
                [call('write_script',path='hello.sk',content=code,draft_id=did)],
                [call('reload_script',target_path='hello.sk',draft_id=did)],
                [call('review_draft',draft_id=did,approved=False,feedback='Mock compiler NBT error')],
                [call('send_message',recipient='swe',content='Repair the mock compiler NBT error')]])
            self.assertEqual(result['drafts'][did].status,'REJECTED')
            self.assertEqual(result['next_agent'],'swe')
            self.assertEqual(result['retry_count'],1)
            self.assertIn('NBT',result['compiler_error'])
            self.assertEqual((self.root/'hello.sk').read_text(),code)
        await self.episode(scenario)

    async def test_12_original_dispatch_errors_are_observed_before_validation(self):
        async def scenario(state):
            from langchain_core.messages import ToolMessage
            self.assertIs(base.ToolMessage, ToolMessage)
            result, model = await self.turn(state, [
                [call('missing_tool', value='unchanged proposal'),
                 call('write_script', path='missing-content.sk')],
                [call('send_message', recipient='user', content='Fixture handled errors')]])
            self.assertIs(base.ToolMessage, ToolMessage)
            self.assertIsInstance(model.inputs[1][-2], ToolMessage)
            self.assertIsInstance(model.inputs[1][-1], ToolMessage)
            unknown = json.loads(model.inputs[1][-2].content)
            invalid = json.loads(model.inputs[1][-1].content)
            self.assertEqual(unknown, {'error': 'Unknown tool: missing_tool'})
            self.assertTrue(invalid['blocked'])
            self.assertIn('content', invalid['error'])
            self.assertEqual(result['final_response'], 'Fixture handled errors')
            self.assertFalse((self.root/'missing-content.sk').exists())
        _, trace = await self.episode(scenario)
        events = trace['events']
        calls = [e for e in events if e['kind'] == 'tool_call']
        self.assertEqual([e['tool'] for e in calls], ['missing_tool', 'write_script', 'send_message'])
        self.assertEqual(calls[0]['arguments'], {'value': 'unchanged proposal'})
        for call_event in calls:
            results = [e for e in events if e['kind'] == 'tool_result' and e['callId'] == call_event['callId']]
            self.assertEqual(len(results), 1)
            self.assertGreater(results[0]['sequence'], call_event['sequence'])
        # Validation failed in the unchanged dispatcher, before any write gate.
        self.assertFalse(any(e.get('data', {}).get('gateRecord', {}).get('request', {}).get('action') == 'write_script'
                             for e in events))

    async def test_13_inspection_history_survives_turns_without_unseen_inputs(self):
        async def scenario(state):
            did = await self.draft()
            await self.turn(state, [[call('inspect_draft', draft_id=did)],
                                    'Offline development fixture ends inspection turn'])
            result, model = await self.turn(state, [
                [call('review_draft', draft_id=did, approved=True, feedback='Historical inspection')],
                [call('write_script', path='hello.sk', content=CODE, draft_id=did)],
                [call('send_message', recipient='user', content='Fixture wrote reviewed version')]])
            self.assertEqual(result['drafts'][did].status, 'WRITTEN')
            self.assertEqual((self.root/'hello.sk').read_text(), CODE)
            self.assertEqual(len(model.inputs[0]), 2)  # Actual new turn has no old ToolMessage.
        await self.episode(scenario)

    async def test_14_missing_delete_does_not_record_confirmed_deletion(self):
        async def scenario(state):
            did = await self.draft('', 'absent.sk', 'DELETE')
            result, model = await self.turn(state, [
                [call('inspect_draft', draft_id=did)],
                [call('review_draft', draft_id=did, approved=True, feedback='Delete requested')],
                [call('delete_script', path='absent.sk', draft_id=did)],
                [call('send_message', recipient='user', content='Fixture target already absent')]])
            self.assertEqual(json.loads(model.inputs[3][-1].content),
                             {'deleted': False, 'path': 'absent.sk', 'draft_id': did})
            # Retain the original status update without claiming an unlink.
            self.assertEqual(result['drafts'][did].status, 'WRITTEN')
        _, trace = await self.episode(scenario)
        deletion_gates = [e['data']['gateRecord'] for e in trace['events']
                          if e.get('data', {}).get('gateRecord', {}).get('request', {}).get('action') == 'delete_script']
        self.assertEqual(len(deletion_gates), 1)
        gate = deletion_gates[0]
        self.assertTrue(gate['effectCalled'])
        committed = gate['committedInputs']
        self.assertTrue(any(row['predicate'] == 'Field' and row['args'][1:] == ['draft_status', 'WRITTEN']
                            for row in committed))
        self.assertFalse(any(row['predicate'] == 'Event' and row['args'][2] == 'delete_script'
                             for row in committed))
        self.assertFalse(any(row['predicate'] == 'Field' and row['args'] == [gate['id'], 'outcome', 'deleted']
                             for row in committed))

if __name__=='__main__':
    unittest.main()
