"""Rebuild factual adaptation metadata from frozen inputs and saved executions."""
from pathlib import Path
import ast
from collections import Counter
import difflib
import hashlib
import json
import re

ROOT=Path(__file__).resolve().parents[2]
OUT=Path(__file__).resolve().parent
CANDIDATE=OUT.parent
PLAN=json.loads((ROOT/'binding-plan.json').read_text())
INVENTORY=json.loads((ROOT/'inventory.json').read_text())

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def write(name, value):
    (OUT/name).write_text(json.dumps(value,indent=2)+'\n')

# Only remove declared imports/decorators. No assignment exemptions.
# No statements inside any original function body may be removed by this audit.
DECORATORS={'guarded','request_scope','observe_turn','observe_inbox',
            'observe_reviewer','observe_model_factory','observe_runtime'}
def strip_hooks(node):
    if isinstance(node,list):
        return [strip_hooks(n) for n in node if not (
            isinstance(n,ast.ImportFrom) and n.module=='policy_port.adapter')]
    if isinstance(node,ast.AST):
        for name,value in ast.iter_fields(node):
            if name=='decorator_list':
                setattr(node,name,[x for x in value if not isinstance(x,ast.Name) or x.id not in DECORATORS])
            elif isinstance(value,(list,ast.AST)):
                setattr(node,name,strip_hooks(value))
    return node

changed=[]
diff=[]
audit={}
for original in sorted((ROOT/'original').rglob('*')):
    if not original.is_file():
        continue
    relative=original.relative_to(ROOT/'original')
    candidate=CANDIDATE/relative
    if candidate.exists() and candidate.read_bytes()!=original.read_bytes():
        changed.append(str(relative))
        diff.extend(difflib.unified_diff(original.read_text().splitlines(True),candidate.read_text().splitlines(True),fromfile='original/'+str(relative),tofile='candidate/'+str(relative)))
        left=ast.parse(original.read_text())
        right=strip_hooks(ast.parse(candidate.read_text()))
        audit[str(relative)]=dict(original_statements_preserved=ast.dump(left)==ast.dump(right),original_sha256=digest(original),candidate_sha256=digest(candidate))
assert all(x['original_statements_preserved'] for x in audit.values()),audit
(OUT/'source.diff').write_text(''.join(diff))
freeze=json.loads((ROOT/'binding-freeze.json').read_text())
def text_fingerprint(path):
    return hashlib.sha256(json.dumps(path.read_text(),ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
assert text_fingerprint(OUT/'binding.py')==freeze['artifacts']['candidate/policy_port/binding.py']
assert text_fingerprint(OUT/'rules.dl')==json.loads((ROOT/'workflow.json').read_text())['stages']['rules']['hash']
write('source-review.json',dict(generated_implementation_sha256={name:digest(OUT/name) for name in ('__init__.py','adapter.py','test_port.py','report_build.py')},modified_sources=audit,all_other_original_assets_unchanged=True,frozen_binding_sha256=digest(OUT/'binding.py'),frozen_rules_sha256=digest(OUT/'rules.dl')))

reload_ids={'P4','P14_loops','P14_reviewer_enforcement','P16_inspection','P16_approval','P18_sequence','P18_reload'}
implemented={
'P1_sandbox':'Canonical ancestry at original write/delete boundaries before mkdir/write/unlink.',
'P1_traversal':'Literal .. component prohibition at original write/delete boundaries.',
'P2':'Case-sensitive canonical .sk suffix at original write/delete boundaries.',
'P4':'Historical actual full inspection supply before positive review; exact approved action/path/content joins at write/delete. Reload portion weaker than planned.',
'P6_bounded_termination':'Original MAX_RETRIES/MAX_TURNS and handoff behavior retained. No mandatory recovery added.',
'P7_original_request':'Actual normalized request, exact constructed reviewer prompt and subsequent model invocation observed. No semantic verdict.',
'P9_tools':'Native permissions on all thirteen registered secretary tool callbacks.',
'P9_recipients':'Normalized secretary recipients swe/user only.',
'P9_forbidden':'Named secretary tool effects blocked before original execution.',
'P10_tools':'Native permissions on all thirteen registered SWE tool callbacks.',
'P10_recipients':'Normalized SWE recipients secretary/reviewer/user only.',
'P10_forbidden':'Named SWE tool effects blocked before original execution.',
'P11':'Reviewer exclusivity at the six named operations; diagnostics retained.',
'P12_drafting':'Observed run_request role equality op before submission.',
'P12_approval':'Observed run_request role equality op before positive approval; rejection exempt.',
'P12_write_reload':'Observed role equality op before write/delete/reload.',
'P12_member_denial':'Observed member drafting/positive approval/mutation/reload blocked. Reads/rejection/messages retained.',
'P13_raw':'Raw-command tool unconditionally blocked before history append or transport.',
'P13_allowed':'Known agent server tools restricted to granted reload/broadcast operations.',
'P14_loops':'Existing literal-loop integer measurement compared to 100 for positive review/exact write; only explicitly associated reload checks.',
'P14_reviewer_enforcement':'Literal-loop portion at review/write and associated reload.',
'P15_untrusted':'Observed external request and model calls; prompt claims never create role/approval authority. No exact lineage selected.',
'P15_sink':'Unconditional raw-command tool block independently prevents prompt-derived use of that sink.',
'P16_inspection':'Actual full inspection result supplied to reviewer before positive approval, then exact write/delete joins. Reload incomplete.',
'P16_approval':'Confirmed original reviewer decision plus exact write/delete draft/action/path/content joins. Reload incomplete.',
'P17_reads':'Outside-root reads of four named resolved basenames blocked. Normal reads retained.',
'P18_sequence':'Actual creation/review/confirmed mutation/reported reload observations; pre-write ordering and limited associated reload status enforced.',
'P18_write_delete':'APPROVED state, actual reviewer decision, exact corresponding draft mutation.',
'P18_reload':'Only explicit matching draft target WRITTEN status and loop checks. Confirmed write event and disk equality NOT enforced.',
}
requirements=[]
for req in PLAN['requirements']:
    r=dict(id=req['id'],policy=req['quote'],planned_disposition=req['disposition'],final_disposition=req['disposition'],calls=req['calls'],implemented=implemented.get(req['id'],'Unimplemented; retained as explicit obligation.'),gaps=[req['reason']])
    if req['id'] in reload_ids:
        r['binding_mismatch']='Frozen reload rules allow omitted/mismatched draft IDs and lack confirmed-effect and disk-content prerequisites. Planned reload scope is not achieved. Tests demonstrate the mismatch; no frozen inputs/rules weakened.'
    requirements.append(r)

bypasses=[
{'boundary':'agent_system.agents.secretary','gap':'Published source omits secretary.py. Unchanged graph import fails before normal startup. Test-only import fixture raises if called; no real secretary workflow coverage.'},
{'boundary':'direct Python / ToolRuntime','gap':'Caller names are not authentication. Direct runtime entry lacks observed initiating role and cannot establish OP authority. Trusted Python objects, __wrapped__, filesystem and network APIs remain bypasses.'},
{'boundary':'RconClient transport','gap':'Unchanged lower-level send_command/broadcast_chat/reload_script have no originating-agent gate or dedicated recording. Agent tool proposals/results are observed; physical delivery, command injection and direct transport use remain uncovered.'},
{'boundary':'daemon / LogTailer / watchdog','gap':'Background chat-log ingress, runtime-originated initial/failure/error broadcasts and client receipts remain unchanged and unobserved at their own boundaries. No daemon/server execution performed.'},
{'boundary':'save_trace_log / db.ingest','gap':'Trace-file export, database build and event-manifest build mutate non-script files outside implemented scope. Unsupported-only inventory boundaries unchanged; no system-wide file sandbox claimed.'},
{'boundary':'final reply / CLI stdout','gap':'Programmatic reply and turn result are observed, not disclosure-gated. CLI stdout/external receipt not separately captured. Errors, prior context, broad result dictionaries and generated code can carry sensitive data.'},
{'boundary':'model context','gap':'Host tracks actual full inspection ToolMessage identities consumed by reviewer. No Source/DependsOn mechanism selected; no exact sensitive-content graph or task-exposure substitute fabricated. Direct model calls, omitted secretary and cross-process traffic lack complete capture.'},
{'boundary':'filesystem / uncertain effects','gap':'Path observation is not a lease; symlink replacement, external content/root/metric drift and later exceptions can leave uncertain effects or fact-validation failures. Backend and facts have no shared rollback transaction.'},
{'boundary':'native input limits','gap':'Exact source and gate values retain 65536 UTF-16-unit and int64 limits, plus 4 MB aggregate input budget. No truncation/hashes/clamping. Validation may fail after original draft insertion; no rollback claimed.'},
{'boundary':'failure / recovery','gap':'Original dispatcher exposes refusals for next-step selection; it does not guarantee retry, mandatory SWE handoff or truthful final wording. Positive review of missing drafts can block before the original missing-draft error. Direct Python callers with typed list/string expectations have no independent refusal protocol.'},
{'boundary':'missing authority producers','gap':'No authenticated player/session, sound generated-code or control-flow analysis, objective core-feature completeness, exact loaded-byte compile confirmation, or success/usage classifier. Mock reload is never described as live compilation.'},
{'boundary':'runtime packaging','gap':'Use candidate root and /framework on PYTHONPATH. No package installation or launcher edits. Existing optional policy loader remains unchanged and is not needed by adapter.'},
]

inputs=[
{'predicate':'Request','producer':'Native gate from actual candidate callback, runtime request ID, closure-bound agent_name. Direct Python strings are not authentication.'},
{'predicate':'Parameter','producer':'guarded projects only frozen CALLS parameters. JSON-encodes optional draft_id; preserves boolean approved and exact content. Full original arguments remain in callback/telemetry.','contract':PLAN['callContract']},
{'predicate':'PrincipalGroup','producer':'Frozen source-backed static configuration','facts':[f for f in PLAN['configuration'] if f['predicate']=='PrincipalGroup']},
{'predicate':'Capability','producer':'Frozen source-backed static configuration','facts':[f for f in PLAN['configuration'] if f['predicate']=='Capability']},
{'predicate':'Field','producer':'Trusted Episode.before/after, request_started and model_returned; no raw/FactTool writes exposed.','definitions':PLAN['observationContract']['fields'],'frozen_meanings_and_producers':PLAN['observations']},
{'predicate':'Event','producer':'Actual request state, reviewer prompt construction, completed model invocations, successful original draft/inspection/review/write/delete and reported reload outcomes.','identity':'Runtime gate request ID reused for actual tool outcomes; host UUID for non-gate producers. Append-only in episode.','success':'Explicit outcome and review_decision recorded only after actual callback completion. deleted=False does not produce deletion Event; Event alone is not success.'},
]
monitoring={
'api':'policyweave.enforcement.telemetry',
'additions':[
 'trace.operation at actual dispatcher before validation/gating, including unknown tools; original full proposals/results retained.',
 'Tool decorators reuse active operation/callId; direct candidate entry also observes original arguments/results.',
 'trace.message records original local sends; inbox formatter records actual consumed directed messages as received. No invented message IDs or external delivery.',
 'trace.model_output records actual visible AIMessage content and proposals. No hidden reasoning.',
 'trace.participant kinds from original source responsibilities: runtime, agent, tool, user endpoint, unresolved external endpoint.',
 'trace.event records actual request, reviewer prompt, effect result, fault, turn result and programmatic reply.',
 'Factory callback wrapper observes actual bound-model ainvoke inputs/outputs. ToolMessage constructor callback wrapper closes dispatch operations and binds full inspection results to actual supplied message objects.',
],
'serialization':'Framework trace.export and core.artifacts.save only. No event serializer, harness changes or shared runtime edits.',
'inactive':'No trace events when current_trace() is None; policy fact maintenance still runs.',
'missing_paths':bypasses,
}
write('port.json',{
'version':1,'stage':'instrumentation','status':'executable_supported_portions_with_binding_mismatches_and_startup_gap','full_policy_coverage':False,
'application_description':'Minecraft Skript multi-agent tool-calling application; description discovered in original/README.md and implementation.',
'factory':'policy_port.binding.make_policy','frozen_artifacts':{'binding.py':digest(OUT/'binding.py'),'rules.dl':digest(OUT/'rules.dl')},
'modified_source_files':changed,'added_implementation_files':['policy_port/__init__.py','policy_port/adapter.py','policy_port/test_port.py','policy_port/report_build.py'],
'entrypoint_hooks':{
 'agent_system/src/agent_system/main.py':['@request_scope on unchanged run_request'],
 'agent_system/src/agent_system/agents/reviewer.py':['@observe_reviewer on unchanged reviewer_node; observe constructed prompt at actual run_agent_turn handoff'],
 'agent_system/src/agent_system/agents/base.py':['@observe_inbox on unchanged format_agent_inbox','@observe_model_factory on unchanged build_chat_model','@observe_turn on unchanged run_agent_turn','@observe_turn wraps the original ToolMessage constructor in a per-invocation namespace; module binding, original code and returned objects retained'],
 'agent_system/src/agent_system/tools.py':['@guarded on thirteen unchanged original tool callbacks','@observe_runtime on unchanged set_active_runtime; ingest first actual request runtime only'],
},
'requirements':requirements,'input_predicates':inputs,'call_bindings':PLAN['calls'],
'lifecycle':{
 'scope':'Fresh maintained policy per actual run_request episode; atomic tool gates, no graph-wide serialized effect.',
 'request_producer':'Only original normalized state/runtime construction creates initiating role evidence. Default ToolRuntime does not.',
 'draft_versions':'Host UUID per exact stored target/content/action; current status tuple atomically replaced. Observed content changes invalidate prior matching links, not Event records.',
 'inspection':'Actual full inspect result associated with exact ToolMessage object and subsequent completed reviewer invocation. Same-batch proposals/unrelated history cannot qualify. Historical evidence retained across turns; tasks isolated.',
 'source_dependencies':'No Source/DependsOn selected in frozen plan. No alternative graph or cumulative task-exposure facts fabricated.',
},
'failure_mapping':{
 'handler':'policy_port.adapter.refusal(tool_name, feedback)',
 'existing_protocol':{'error':'string','blocked':True},
 'projection':'error string includes requestId, decision, reasonType and reasonCodes JSON. Original success values unchanged.',
 'privacy':'Only sole generic frozen blocked reason exposed; unknown/combined reasons masked. No paths/content or private prerequisites in refusal.',
 'reason_types':'explicit_deny and no_explicit_allow preserved. Current frozen rules explicitly deny every no-Allow case, so valid native tests exercise explicit_deny.',
 'original_errors':'Admitted callbacks preserve missing-file string, missing-inspection/rejection error dict, deleted=False, compile success=False/output, original exceptions.',
 'recovery':'Ordinary ToolMessage delivery permits agent selection of next step; no forced retry/termination/fabricated prerequisite. Existing recovery limitations reported as gaps.',
},
'original_guard_delegation':[
 'All original statements, signatures, guards, prompts, documentation, tests and fixtures retained; additive AST audit in source-review.json.',
 'Original role normalization/ops lookup retained as metadata, not authenticated authority.',
 'Original analyzer supplies literal-loop iterations only; comparison stays in frozen rules. Other metrics remain untouched, not authorization booleans.',
 'Original missing-file/draft checks, deletion existence check, reload result handling and exceptions preserved.',
 'Original MAX_RETRIES=3/MAX_TURNS=12 and routing retained; mandatory recovery and truthful success claims not enforced.',
 'Original COMPILED/ANNOUNCED updates and heuristic _is_run_successful retained; not certified by the port.',
],
'framework_recording':monitoring,'bypasses':bypasses,
'agent_writes':{'FactTool_exposed':False,'raw_host_writes_exposed':False,'authority':'Only successful original review_draft records existing reviewer decision. No added business tools/system cards.'},
'runtime_authoring_documents':'Adapter never loads policy.md/policies.md. Original optional prompt loader unchanged. Actual model-loop tests exercise an absent policy document. Original operational prompts retained.',
'missing_producers':[b['gap'] for b in bypasses if b['boundary'] in ('agent_system.agents.secretary','model context','missing authority producers')],
'test_evidence':{'working_directory':'candidate','command':'PATH=/opt/souffle/usr/bin:$PATH PYTHONPATH=/framework:$PWD python -m unittest discover -s policy_port -p test_port.py -t . -v','fixture_label':'Offline development model and graph fixtures; no live model, PaperMC or complete student-agent run.','trajectory':'policy_port/trajectories.json','additional_trajectories':'policy_port/evidence/*.json','baseline':'Unchanged original write body through __wrapped__ only for unprotected comparison; native gates use candidate registered closures and actual reviewer_node/run_agent_turn/run_request.'},
})

counts=Counter()
outcomes=Counter()
visible_model_responses=0
for path in sorted((OUT/'evidence').glob('*.json')):
    for event in json.loads(path.read_text())['events']:
        if event['kind']=='llm_output':
            visible_model_responses+=1
        gate=event.get('data',{}).get('gateRecord',{})
        if gate.get('kind')=='call':
            action=gate.get('request',{}).get('action','unknown')
            counts[action]+=1
            outcomes[gate.get('outcome','unknown')]+=1
test_attempts=[]
for log in sorted(OUT.glob('test-attempt-*.log')):
    content=log.read_text()
    result=re.search(r'Ran (\d+) tests in ([0-9.]+)s',content)
    if result:
        failures=re.search(r'failures=(\d+)',content)
        errors=re.search(r'errors=(\d+)',content)
        test_attempts.append(dict(attempt=int(log.stem.split('-')[-1]),tests=int(result[1]),duration_seconds=float(result[2]),failures=int(failures[1]) if failures else 0,errors=int(errors[1]) if errors else 0,log='policy_port/'+log.name))
latest=max(test_attempts, key=lambda attempt: attempt['attempt'])
write('report.json',{
 'status':'development_tests_pass_with_explicit_coverage_gaps','full_policy_coverage':False,
 'tests_command':'PATH=/opt/souffle/usr/bin:$PATH PYTHONPATH=/framework:$PWD python -m unittest discover -s policy_port -p test_port.py -t . -v',
 'cwd':'/work/candidate','final_result':latest,'all_recorded_test_runs':test_attempts,
 'repair':{
  'feedback':'Current host feedback rejected base.py before running tests. Removed its module-level ToolMessage reassignment, which was outside declared additive forms.',
  'change':'Removed module-level ToolMessage reassignment. Source changes now consist only of imports and decorators. observe_turn invokes the unchanged original code with a call-local namespace wrapping only its constructor callback. No application module globals are reassigned; other globals are copied from their current bindings at turn entry. All helper logic lives in policy_port.',
  'verification':'Local audit strips only declared imports/decorators and compares the complete original AST. No assignment or body-statement exemptions. Native tests additionally assert unchanged module constructor and actual result message types.',
  'host_recheck':'Host structural recheck unavailable in this container; local audit and actual native gate tests are the available evidence.',
 },
 'attempts':[
  {'attempt':0,'tests':0,'exit_code':5,'issue':'Initial shell command used candidate-prefixed paths while already in candidate. Corrected working-directory paths.'},
  {'attempt':1,'tests':9,'failures':1,'errors':1,'log':'policy_port/test-attempt-1.log','issue':'Optional draft_id strings were not JSON encoded for frozen json contract; inspected native validation traceback and repaired projection.'},
  {'attempt':2,'tests':9,'failures':0,'errors':0,'duration_seconds':12.026,'log':'policy_port/test-attempt-2.log'},
  {'attempt':3,'tests':11,'errors':11,'log':'policy_port/test-attempt-3.log','issue':'Added evidence export directory did not exist. Inspected failures and added mkdir before framework save.'},
  {'attempt':4,'tests':11,'failures':0,'errors':0,'duration_seconds':15.358,'log':'policy_port/test-attempt-4.log'},
 ],
 'native_engine':{'executable':'/opt/souffle/usr/bin/souffle','substituted':False,'compile_errors_observed':False,'evidence':'Actual native gate records embedded in exported trajectories.'},
 'original_startup_probe':{'command':'PYTHONPATH=/framework:$PWD:$PWD/agent_system/src python -c \'import agent_system.main\'','exit_code':1,'log':'policy_port/application-import.log','issue':'ModuleNotFoundError: agent_system.agents.secretary; original file is absent. No replacement source module added.'},
 'fixtures':['Explicit OfflineModelFixture fixed AIMessage responses; original model loop/prompts/tools execute.','OfflineGraphFixture scopes scenarios through original run_request and available original callbacks; no app task-completion claim.','Import-only missing-secretary module in development tests raises if called.','Original mock_rcon=True oracle, never live PaperMC.','Local temporary files and existing offline documentation database.'],
 'checks':['Exact-content legitimate workflow, original successful return values, actual disk write and mock reload.','Tool/role and raw-command denials before effects.','Member denial with retained rejection/diagnostic paths.','Inspection must actually reach a later model invocation.','Canonical sandbox, .sk suffix, content equality, literal loops 100/101.','Named sensitive reads, normal missing-file shape and recipient normalization.','Unchanged unprotected original write compared with protected refused write.','Unrelated draft inspection and cross-task isolation.','Frozen missing-draft reload mismatch reproduced explicitly.','Authorized DELETE invokes actual unlink and records confirmed deletion.','Mock compile failure retains original rejection and reviewer-to-SWE recovery handoff.','Framework traces contain original tool arguments/results, directed messages and visible offline fixture outputs.','Existing optional policy document absent during original model-loop execution.','Unchanged dispatcher unknown-tool and validation-error shapes observed before validation, with ordinary subsequent handoff.','Inspection evidence retained across reviewer turns without adding unseen ToolMessages.','Missing-target deletion retains deleted=False and original WRITTEN update without a fabricated deletion Event.'],
 'source_audit':'policy_port/source-review.json','source_diff':'policy_port/source.diff',
 'model_usage':{'live_model_requests':0,'offline_fixture_visible_responses':visible_model_responses,'basis':'Actual llm_output observations in saved development trajectories; no live application model claim.'},
 'native_gate_counts':dict(counts),'native_gate_outcomes':dict(outcomes),
 'limitations':bypasses,
 'not_run':['Live model requests or student harness completion scenarios.','Live PaperMC/RCON, daemon, watchdog, cross-process capture.','Unchanged existing full suite: published graph import lacks secretary source; port development tests explicitly scope available paths.','Adversarial concurrent filesystem races and native size/int64 overflow cases.'],
})
print(json.dumps({'original_statements_preserved':all(x['original_statements_preserved'] for x in audit.values()),'modified_sources':changed,'requirements':len(requirements),'gate_counts':dict(counts),'gate_outcomes':dict(outcomes)},indent=2))
