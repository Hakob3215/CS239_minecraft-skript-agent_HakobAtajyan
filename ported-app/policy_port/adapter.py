"""Trusted observation and mediation; business decisions live in the frozen rules."""
from contextvars import ContextVar
from functools import wraps, partial
import inspect
import json
from uuid import uuid4
from types import FunctionType

from policyweave.enforcement.telemetry import current_trace, observe_operation
from policy_port.binding import make_policy, CALLS

_EPISODE = ContextVar('port_episode', default=None)
_INVOCATION = ContextVar('port_invocation', default=None)
_DISPATCH = ContextVar('port_dispatch', default=None)
_TURN = ContextVar('port_turn', default=None)
_REVIEWER = ContextVar('port_reviewer', default=None)


def observation(actor, **data):
    trace = current_trace()
    if trace:
        trace.participant('application', kind='runtime')
        trace.event('state', actor, data=data)


def refusal(tool_name, feedback):
    # The dispatcher already uses error:string / blocked:bool. Only the frozen
    # generic reason is public; unknown future reasons retain privacy masking.
    public = dict(feedback)
    public['reasonCodes'] = (['blocked'] if feedback['reasonCodes'] == ['blocked'] else [])
    return {'error': 'Policy refusal: ' + json.dumps(public, sort_keys=True), 'blocked': True}


class Episode:
    def __init__(self):
        self.task = 'task-' + uuid4().hex
        self.versions = {}
        self.inspections = {}  # actual ToolMessage identities, never content matches
        self.pending = None
        self.policy = make_policy(before=self.before, after=self.after, refusal=refusal)

    def fields(self, facts, obj, values):
        for name, value in values.items():
            if value is not None:
                facts.put('Field', obj, name, value)

    def draft(self, facts, rt, draft_id, *, created=False):
        draft = rt.drafts.get(draft_id)
        if draft is None or (not created and draft_id not in self.versions):
            return None
        identity = (draft.target_path, draft.content, draft.action)
        previous = self.versions.get(draft_id)
        if previous is None or previous[0] != identity:
            if previous:
                reviews = {e[0] for e in facts.rows('Event') if e[2] == 'review_draft'}
                for row in facts.rows('Field'):
                    if row[0] in reviews and row[1:] == ('draft_id', draft_id):
                        facts.delete('Field', *row)
                for row in facts.rows('Field'):
                    if row[0] == previous[1]:
                        facts.delete('Field', *row)
            node = 'draft-' + uuid4().hex
            self.versions[draft_id] = (identity, node)
        else:
            node = previous[1]
        for row in facts.rows('Field'):
            if row[0] == node and row[1] == 'draft_status':
                facts.delete('Field', *row)
        self.fields(facts, node, dict(task=self.task, draft_id=draft_id,
            draft_content=draft.content, draft_action=draft.action,
            draft_status=draft.status,
            resolved_path=str((rt.scripts_root / draft.target_path).resolve()),
            max_loop_count=draft.metrics.max_loop_count))
        return node

    def before(self, context):
        fn, values, rt = _INVOCATION.get()
        request = context['request']
        q, action = request['id'], request['event']
        facts = context['facts']
        self.fields(facts, q, {'task': self.task})
        draft_id = values.get('draft_id')
        self.fields(facts, q, {'draft_id': draft_id})
        if draft_id:
            self.draft(facts, rt, draft_id)
        if action in ('read_file', 'write_script', 'delete_script', 'reload_script'):
            raw = values.get('path', values.get('target_path'))
            clean = raw.replace('\\', '/').lstrip('/')
            if action == 'reload_script':
                clean = clean.strip('/')
                if clean.startswith('scripts/'):
                    clean = clean[len('scripts/'):].strip('/')
            target = (rt.scripts_root / clean).resolve()
            fields = dict(resolved_path=str(target))
            if action != 'reload_script':
                fields['scripts_root'] = str(rt.scripts_root.resolve())
                for parent in target.parents:
                    facts.put('Field', q, 'path_ancestor', str(parent))
                for component in raw.replace('\\', '/').split('/'):
                    facts.put('Field', q, 'path_component', component)
            if action == 'read_file':
                fields['path_basename'] = target.name
            if action in ('write_script', 'delete_script'):
                fields['path_suffix'] = target.suffix
            self.fields(facts, q, fields)
        if action == 'send_message':
            self.fields(facts, q, {'recipient': values['recipient'].strip().lower()})
        if action == 'reload_script':
            self.fields(facts, q, {'mock_rcon': str(rt.mock_rcon).lower()})

    def after(self, context, result):
        fn, values, rt = _INVOCATION.get()
        request = context['request']
        action, q = request['event'], request['id']
        p = self.policy
        draft_id = result.get('draft_id') if isinstance(result, dict) else None
        node = None
        if isinstance(result, dict) and 'error' not in result:
            if action == 'submit_draft' and draft_id in rt.drafts:
                node = self.draft(p, rt, draft_id, created=True)
            elif draft_id in self.versions:
                node = self.draft(p, rt, draft_id)
        outcome = None
        if action == 'submit_draft' and node:
            outcome = 'draft_created'
        elif action == 'inspect_draft' and node:
            outcome = 'inspection_returned'
        elif action == 'review_draft' and node:
            outcome = 'review_recorded'
            self.fields(p, q, dict(reviewer=request['principal'], review_decision=result['status']))
        elif action == 'write_script' and result.get('written') is True:
            outcome = 'written'
        elif action == 'delete_script' and result.get('deleted') is True:
            outcome = 'deleted'
        elif action == 'reload_script' and 'success' in result:
            outcome = 'compile_reported_success' if result['success'] else 'compile_reported_failure'
        if outcome:
            p.put('Event', q, request['principal'], action)
            self.fields(p, q, dict(task=self.task, draft_id=draft_id, outcome=outcome))
        if action == 'send_message' and result.get('sent') is True:
            trace = current_trace()
            if trace:
                recipient = result['recipient']
                kind = ('agent' if recipient in ('secretary', 'swe', 'reviewer')
                        else 'user' if recipient in ('user', 'player', 'end') else 'environment')
                trace.participant(recipient, kind=kind)
                trace.message(request['principal'], [recipient], values['content'], phase='sent')
        if action in ('write_script', 'delete_script', 'reload_script', 'broadcast_chat'):
            observation('application', observation='business_effect_result', action=action,
                        result=result, mock_rcon=rt.mock_rcon)
        return result


def request_scope(fn):
    signature = inspect.signature(fn)
    @wraps(fn)
    async def wrapped(*args, **kwargs):
        scope = Episode()
        scope.role_override = signature.bind(*args, **kwargs).arguments.get('player_role') is not None
        scope.request_observed = False
        token = _EPISODE.set(scope)
        try:
            result = await fn(*args, **kwargs)
            observation('application', observation='programmatic_reply', result=result)
            return result
        except BaseException as error:
            observation('application', observation='request_fault', error_type=type(error).__name__)
            raise
        finally:
            _EPISODE.reset(token)
    return wrapped


def observe_runtime(fn):
    """Observe the real runtime constructed by run_request, before graph execution."""
    @wraps(fn)
    def wrapped(runtime):
        scope = _EPISODE.get()
        if scope and not scope.request_observed and runtime is not None:
            request_started(runtime, runtime, scope.role_override)
            scope.request_observed = True
        return fn(runtime)
    return wrapped


def request_started(runtime, initial_state, role_override):
    scope = _EPISODE.get()
    if scope:
        def ingest(facts):
            scope.fields(facts, scope.task, {'player_role': initial_state.player_role,
                'mock_rcon': str(runtime.mock_rcon).lower()})
            event_id = 'request-' + uuid4().hex
            facts.put('Event', event_id, 'application', 'request_role_input')
            scope.fields(facts, event_id, {'task': scope.task})
        scope.policy.update(ingest)
        trace = current_trace()
        if trace:
            trace.participant('user', kind='user')
        observation('application', observation='request_role_input', task=scope.task,
            player=initial_state.player, player_role=initial_state.player_role,
            role_override=role_override, raw_prompt=initial_state.raw_prompt)


def guarded(fn):
    signature = inspect.signature(fn)
    @wraps(fn)
    async def wrapped(*args, **kwargs):
        from agent_system.tools import get_active_runtime
        values = dict(signature.bind(*args, **kwargs).arguments)
        principal = values.pop('caller')
        rt = get_active_runtime()
        scope = _EPISODE.get()
        if scope is None:
            # No observed initiating role for direct runtime calls.
            scope = getattr(rt, '_port_scope', None)
            if scope is None:
                scope = Episode()
                rt._port_scope = scope
        arguments = {k: (json.dumps(values[k], ensure_ascii=False) if encoding == 'json' else values[k])
                     for k, encoding in CALLS[fn.__name__].items() if k in values}
        token = _INVOCATION.set((fn, values, rt))
        trace = current_trace()
        if trace:
            trace.participant(principal, kind='agent')
            trace.participant(fn.__name__, kind='tool')
        cm = observe_operation(principal, fn.__name__, values)
        try:
            with cm as recorded:
                # fn is the unchanged original coroutine, also held in this frame
                # while awaiting the native gate, for stack-based boundary evidence.
                result = await scope.policy.acall(principal, fn.__name__, arguments, partial(fn, *args, **kwargs))
                if recorded is not None:
                    recorded['value'] = result
                return result
        finally:
            _INVOCATION.reset(token)
    return wrapped


def reviewer_prompt(state, user_prompt):
    scope = _EPISODE.get()
    if scope:
        event_id = 'reviewer-prompt-' + uuid4().hex
        def ingest(facts):
            facts.put('Event', event_id, 'reviewer', 'reviewer_request_input')
            scope.fields(facts, event_id, {'task': scope.task})
        scope.policy.update(ingest)
    observation('application', observation='reviewer_request_input',
                raw_prompt=state.raw_prompt, user_prompt=user_prompt)


def model_inputs(agent_name, messages):
    scope = _EPISODE.get()
    if scope:
        scope.pending = (agent_name, [scope.inspections[id(m)][1] for m in messages
            if id(m) in scope.inspections and scope.inspections[id(m)][0] is m])
    observation('application', observation='model_invocation_started', agent=agent_name,
                message_count=len(messages))


def model_returned(agent_name, ai_msg):
    scope = _EPISODE.get()
    if scope and scope.pending and scope.pending[0] == agent_name:
        invocation = 'model-' + uuid4().hex
        def ingest(facts):
            facts.put('Event', invocation, agent_name, 'agent_model_inputs')
            scope.fields(facts, invocation, {'task': scope.task})
            if agent_name == 'reviewer':
                for node in scope.pending[1]:
                    facts.put('Field', invocation, 'supplied_inspection', node)
        scope.policy.update(ingest)
        scope.pending = None
    trace = current_trace()
    if trace:
        trace.participant(agent_name, kind='agent')
        trace.model_output(agent_name, {'content': ai_msg.content,
            'tool_calls': getattr(ai_msg, 'tool_calls', [])}, stage='tool-calling response')


def tool_message(tool_name, result, message):
    scope = _EPISODE.get()
    if scope and tool_name == 'inspect_draft' and isinstance(result, dict) and 'error' not in result:
        draft_id = result.get('draft_id')
        version = scope.versions.get(draft_id)
        if version:
            scope.inspections[id(message)] = (message, version[1])


def dispatch_started(actor, name, arguments):
    trace = current_trace()
    if trace:
        trace.participant(actor, kind='agent')
        cm = trace.operation(actor, name, arguments)
        handle = (cm, cm.__enter__())
        _DISPATCH.set(handle)
        return handle
    return None


def dispatch_finished(handle, result):
    if handle:
        cm, outcome = handle
        outcome['value'] = result
        cm.__exit__(None, None, None)
        _DISPATCH.set(None)


def observe_inbox(fn):
    @wraps(fn)
    def wrapped(state, agent_name):
        result = fn(state, agent_name)
        trace = current_trace()
        if trace:
            trace.participant(agent_name, kind='agent')
            for message in state.messages:
                if message.recipient == agent_name:
                    trace.message(message.sender, [agent_name], message.content, phase='received')
        return result
    return wrapped


def observe_turn(fn):
    @wraps(fn)
    async def wrapped(*args, **kwargs):
        turn = {'agent': kwargs['agent_name'], 'calls': [], 'index': 0}
        token = _TURN.set(turn)
        try:
            if _REVIEWER.get() is not None:
                reviewer_prompt(kwargs['state'], kwargs['user_prompt'])
            # Execute the unchanged code with a call-local constructor binding.
            # Never reassign the application's module globals: concurrent turns
            # and consumers of the original message class retain their bindings.
            namespace = dict(fn.__globals__)
            namespace['ToolMessage'] = observe_tool_message(namespace['ToolMessage'])
            callback = FunctionType(fn.__code__, namespace, fn.__name__,
                                    fn.__defaults__, fn.__closure__)
            callback.__kwdefaults__ = fn.__kwdefaults__
            result = await callback(*args, **kwargs)
        except BaseException as error:
            handle = _DISPATCH.get()
            if handle:
                _DISPATCH.set(None)
                handle[0].__exit__(type(error), error, error.__traceback__)
            observation('application', observation='model_or_turn_fault', error_type=type(error).__name__)
            raise
        finally:
            _TURN.reset(token)
        observation('application', observation='agent_turn_result',
            agent=kwargs['agent_name'], next_agent=result['next_agent'],
            final_response=result['final_response'], retry_count=result['retry_count'])
        return result
    return wrapped


def observe_reviewer(fn):
    """Mark actual reviewer-node execution; observe its constructed prompt at handoff."""
    @wraps(fn)
    async def wrapped(*args, **kwargs):
        token = _REVIEWER.set(True)
        try:
            return await fn(*args, **kwargs)
        finally:
            _REVIEWER.reset(token)
    return wrapped


def _next_dispatch(turn):
    """Open the next operation before the unchanged loop looks up/validates it."""
    if turn['index'] < len(turn['calls']):
        call = turn['calls'][turn['index']]
        turn['handle'] = dispatch_started(turn['agent'], call.get('name', ''), call.get('args') or {})


class _ObservedModel:
    def __init__(self, model):
        self.model = model

    def __getattr__(self, name):
        return getattr(self.model, name)

    def bind_tools(self, *args, **kwargs):
        return _ObservedModel(self.model.bind_tools(*args, **kwargs))

    async def ainvoke(self, messages, *args, **kwargs):
        turn = _TURN.get()
        if turn is None:
            return await self.model.ainvoke(messages, *args, **kwargs)
        model_inputs(turn['agent'], messages)
        try:
            result = await self.model.ainvoke(messages, *args, **kwargs)
        except BaseException:
            scope = _EPISODE.get()
            if scope:
                scope.pending = None
            raise
        model_returned(turn['agent'], result)
        turn['calls'] = getattr(result, 'tool_calls', None) or []
        turn['index'] = 0
        _next_dispatch(turn)
        return result


def observe_model_factory(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        return _ObservedModel(fn(*args, **kwargs))
    return wrapped


def observe_tool_message(factory):
    """Wrap only the existing constructor callback at the real result-delivery point."""
    @wraps(factory)
    def wrapped(*args, **kwargs):
        message = factory(*args, **kwargs)
        turn = _TURN.get()
        if turn and turn['index'] < len(turn['calls']):
            call = turn['calls'][turn['index']]
            # This is the actual dispatcher's serialized result, including its
            # original validation/unknown-tool exception shape. No guessed send.
            result = json.loads(message.content)
            dispatch_finished(turn.get('handle'), result)
            tool_message(call.get('name', ''), result, message)
            turn['index'] += 1
            _next_dispatch(turn)
        return message
    return wrapped
