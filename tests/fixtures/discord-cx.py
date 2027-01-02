#!/usr/bin/env python3
"""Stands in for the cx launcher and both assistants. Records every prompt."""
import contextlib, fcntl, json, os, sys, threading, time, uuid
home = os.environ['CX_TEST_HOME']
arguments = sys.argv[1:]

def record(name, value):
    with open(os.path.join(home, name), 'a') as target:
        target.write(json.dumps(value) + '\n')

def rows():
    try:
        with open(os.path.join(home, 'rows.json')) as source:
            return json.load(source)
    except FileNotFoundError:
        return []

def keep(value):
    temporary = os.path.join(home, f'rows.{os.getpid()}')
    with open(temporary, 'w') as target:
        json.dump(value, target)
    os.replace(temporary, os.path.join(home, 'rows.json'))

@contextlib.contextmanager
def editing():
    # A menu rename and another assistant's first turn can overlap. Lock
    # the whole update on a file that survives replacement of rows.json.
    with open(os.path.join(home, 'rows.lock'), 'a') as lockfile:
        fcntl.flock(lockfile, fcntl.LOCK_EX)
        yield rows()

if arguments[:2] == ['env', 'which']:
    store = os.environ.get('CX_ENV_STORE')
    print('Rule: CX_ENV_STORE' if store else 'Rule: path')
    print('Path: ' + os.path.join(home, '.local/share/cx/environments', 'named+' + store if store else os.path.basename(arguments[2])))
    sys.exit()
if arguments[:2] == ['accounts', 'list']:
    print('codex\twork\tsubscription\nclaude\twork\tsubscription'); sys.exit()
if arguments[:2] == ['workflows', 'list']:
    try:
        print(open(os.path.join(home, 'workflows.json')).read())
    except FileNotFoundError:
        print('[]')
    sys.exit()
if arguments[:2] == ['workflows', 'answer']:
    record('workflow-answers', [arguments[2:], sys.stdin.read()])
    result = json.load(open(os.path.join(home, 'answer.json')))
    if isinstance(result, str):
        print('cx: ' + result, file=sys.stderr); sys.exit(1)
    print(json.dumps(result)); sys.exit()
if arguments[:1] == ['workflows']:
    record('workflow-commands', arguments); print(json.dumps(dict(id='aaaaaaaa-0000-4000-8000-000000000001', started=True))); sys.exit()
if arguments[:2] in (['sessions', 'menu-backend'], ['sessions', 'deletion-backend']):
    request = json.loads(sys.stdin.readline()); record('history', request)
    if request['op'] == 'plan':
        if os.path.exists(os.path.join(home, 'deletion.json')):
            print(open(os.path.join(home, 'deletion.json')).read()); sys.exit()
        print(json.dumps(dict(conversations=[[request['agent'], request['id']]], workflows=[], labels={}, running=[], warnings=[], unsaved=[]))); sys.exit()
    if request['op'] == 'list':
        checked = request.get('checkAbsent', []) if os.path.exists(os.path.join(home, 'confirm-absent')) else []
        starts = os.path.join(home, 'starts.json')  # Where compressed Codex conversations began
        print(json.dumps(dict(rows=rows(), absent=checked, starts=json.load(open(starts)) if os.path.exists(starts) else None))); sys.exit()
    if request['op'] == 'messages':
        if os.path.exists(os.path.join(home, 'gone-' + request['id'])):
            print(json.dumps(dict(error='Session no longer exists; refresh the menu.'))); sys.exit(1)
        found = json.load(open(os.path.join(home, 'messages.json'))) if os.path.exists(os.path.join(home, 'messages.json')) else []
        end = len(found) - request.get('skip', 0); first = max(0, end - request['limit'])
        print(json.dumps(dict(more=first > 0, rows=found[first:end]))); sys.exit()
    with editing() as saved:
        row = next((r for r in saved if r['id'] == request['id']), None)
        if not row:
            print(json.dumps(dict(error='Session no longer exists; refresh the menu.'))); sys.exit(1)
        if request['op'] == 'rename': row['name'] = request['value']
        if request['op'] in ('archive', 'restore'): row['archived'] = request['op'] == 'archive'
        if request['op'] == 'remove':
            if os.path.exists(os.path.join(home, 'refuse-delete')):
                print(json.dumps(dict(error='Deletion refused'))); sys.exit(1)
            saved.remove(row)
            receipt = os.path.join(home, 'data', 'discord', 'deleted-'+request['agent']+'-'+request['id'])
            os.close(os.open(receipt, os.O_CREAT | os.O_WRONLY, 0o600))
        keep(saved)
        if request['op'] in ('rename', 'archive', 'restore'):
            root = os.path.join(home, 'data', 'history', request['agent'])
            os.makedirs(root, exist_ok=True)
            with open(os.path.join(root, '.cx-session-change'), 'w'):
                pass
    print(json.dumps(dict(ok=True))); sys.exit()

project, agent, native = arguments[0], arguments[2], arguments[6:]
if os.path.exists(os.path.join(home, 'slow-start')):
    record('starts', os.getpid()); time.sleep(1.5)
if os.path.exists(os.path.join(home, 'refuse')):
    print('cx: The image is missing. Run cx --build.', file=sys.stderr); sys.exit(1)
lock = threading.Lock()
def send(value):
    with lock:
        print(json.dumps(value), flush=True)
def save(identity):
    with editing() as saved:
        if not any(r['id'] == identity for r in saved):
            saved.append(dict(agent=agent, id=identity, name=f'Untitled Session [{identity[:8]}]', project='/workspace', updated=time.time(), archived=False)); keep(saved)
stopped = threading.Event()
ended = threading.Event()
waiting = {}

models = ['alpha', 'simple', 'restricted'] + [f'extra-{i}' for i in range(23)]
levels = ['low', 'high', 'ultra', 'persistent']
model = native[native.index('--model')+1] if '--model' in native else 'alpha'
effort = native[native.index('--effort')+1] if '--effort' in native else 'low'
for arg in native:
    if arg.startswith('model_reasoning_effort='):
        effort = json.loads(arg.partition('=')[2])

def take(prompt, identity):
    record('settings', dict(agent=agent, model=model, effort=effort))
    # Before the thread starts, so that the notes keep the order of the messages.
    record('prompts', dict(agent=agent, id=identity, prompt=prompt, project=project)); save(identity); stopped.clear()

def turn(prompt, identity, say, step, ask, done, agents):
    if 'question' in prompt:
        say('You chose ' + ask() + '.')
    elif 'slow' in prompt:
        step('sleep 60')
        say('Stopped.' if stopped.wait(20) else 'Slept.')
        return done('interrupted' if stopped.is_set() else 'completed')
    elif 'stubborn' in prompt:
        step('ignore everything'); time.sleep(30)
    elif 'follow-up' in prompt:
        time.sleep(1); say('First answer.'); send(dict(type='result', subtype='success', is_error=False, result='', queued_turn_count=1)); time.sleep(.5); os._exit(3)
    elif 'background' in prompt:
        say('Started a server.'); done('completed'); send(dict(type='system', subtype='background_tasks_changed', tasks=[dict(task_id='1')])); return
    elif 'measured' in prompt:  # As in Claude Code 2.1.358 and Codex, with names, times and usage
        now = time.time()
        if agent == 'claude':
            send(dict(type='rate_limit_event', rate_limit_info=dict(unifiedWindows=dict(five_hour=dict(utilization=.82, resetsAt=now + 3600), seven_day=dict(utilization=.14, resetsAt=now + 400000)))))
            send(dict(type='assistant', parent_tool_use_id=None, message=dict(model='claude-alpha', content=[dict(type='text', text='It runs now.')], usage=dict(input_tokens=2, cache_read_input_tokens=28000, cache_creation_input_tokens=1000, output_tokens=255))))
            tasks = [dict(task_id='1', description='Watch the CI ' + os.environ.get('CX_TEST_SECRET', ''), start_time=(now - 60) * 1000), dict(task_id='2', description='Review the code', start_time=now * 1000)]
            changed = lambda tasks: send(dict(type='system', subtype='background_tasks_changed', tasks=tasks))
            changed(tasks); send(dict(type='result', subtype='success', is_error=False, result='', modelUsage={'claude-alpha': dict(contextWindow=1000000), 'claude-small': dict(contextWindow=200000)}))
            ended.wait(20); changed(tasks[1:]); ended.clear(); ended.wait(20); changed([]); return
        state['terminals'] = [dict(itemId='job', command="/usr/bin/bash -lc 'npm run watch'")]
        send(dict(method='account/rateLimits/updated', params=dict(rateLimits=dict(primary=dict(usedPercent=12, windowDurationMins=10080, resetsAt=now + 400000), secondary=None))))
        send(dict(method='thread/tokenUsage/updated', params=dict(threadId=state['id'], tokenUsage=dict(last=dict(totalTokens=13561), total=dict(totalTokens=99999), modelContextWindow=258400))))
        say('It runs now.')
    elif 'files' in prompt:
        say('\n\n'.join('```txt\n' + str(i) * 1600 + '\n```' for i in range(13)))
    elif 'crash' in prompt:
        os._exit(3)
    elif 'nothing here' in prompt:
        say('NOTHING NEW')
    elif 'later nothing' in prompt:
        time.sleep(3); say('NOTHING NEW'); time.sleep(2.8)
    elif 'agents' in prompt:
        agents()
    elif 'two forms' in prompt:  # Claude Code sends some updates as a marked thinking block.
        for words, display in (('Private thought.', None), ('Private summary.', 'summarized'), ('', 'updates'), ('I read the tests.', 'updates')):
            send(dict(type='assistant', parent_tool_use_id=None, message=dict(content=[dict(type='thinking', thinking=words)]), **(dict(thinking_display=display) if display else {})))
        step('npm test'); say('All good.')
    elif 'secret' in prompt:
        say('The token is ghp_' + 'a' * 36 + ' and ' + os.environ.get('CX_TEST_SECRET', ''))
    elif 'long' in prompt:
        say('intro\n\n```diff\n' + '+ line\n' * 500 + '```\n\n' + 'word ' * 900)
    else:
        step('npm test'); say('First part.'); step('Read a.js'); say('Echo: ' + prompt)
    done('completed')

if agent == 'claude':
    identity = native[native.index('--resume') + 1] if '--resume' in native else native[native.index('--session-id') + 1]
    def ask():
        key = str(uuid.uuid4()); waiting[key] = [threading.Event(), None]
        send(dict(type='control_request', request_id=key, request=dict(subtype='can_use_tool', tool_name='AskUserQuestion', input=dict(questions=[
            dict(question='Tea or coffee?', header='Drink', multiSelect=False, options=[dict(label='Tea', description='Hot'), dict(label='Coffee', description='Strong')])]))))
        waiting[key][0].wait(20); return ', '.join((waiting[key][1] or {}).get('updatedInput', {}).get('answers', {}).values())
    def block(value, parent=None): send(dict(type='assistant', parent_tool_use_id=parent, message=dict(content=[value])))
    def agents():
        block(dict(type='tool_use', id='agent-1', name='Task', input=dict(description='Check the docs')))
        block(dict(type='tool_use', id='x', name='Read', input=dict(file_path='/workspace/main/README.md')), 'agent-1')
        block(dict(type='text', text='The docs are fine.'), 'agent-1')
        send(dict(type='user', message=dict(content=[dict(type='tool_result', tool_use_id='agent-1', content='ok')]))); block(dict(type='text', text='All checked.'))
    def work(prompt):
        send(dict(type='system', subtype='init', session_id=identity))
        turn(prompt, identity, lambda t: block(dict(type='text', text=t)), lambda s: block(dict(type='tool_use', id='y', name='Bash', input=dict(command=s))), ask,
             lambda status: send(dict(type='result', subtype='success', is_error=False, result='')), agents)
    for line in sys.stdin:
        value = json.loads(line)
        if value['type'] == 'control_request':
            request = value['request']
            kind = request['subtype']
            result = {}
            if kind == 'interrupt': stopped.set()
            if kind == 'end-a-task': ended.set()  # Only in this fixture
            if kind == 'initialize':
                result = dict(models=[dict(value=name, resolvedModel='claude-'+name, displayName=name,
                                           supportsEffort=name != 'simple', supportedEffortLevels=levels[:2]) for name in models])
            if kind == 'get_settings':
                result = dict(applied=dict(model=model if model.startswith('claude-') else 'claude-'+model, effort=effort))
            if kind == 'set_model':
                if request['model'] == 'restricted':
                    send(dict(type='control_response', response=dict(subtype='error', request_id=value['request_id'], error='Model unavailable')))
                    continue
                model = 'claude-'+request['model']
                result = dict(model=model)
            if kind == 'apply_flag_settings':
                effort = request['settings']['effortLevel']
                result = None
            send(dict(type='control_response', response=dict(subtype='success', request_id=value['request_id'], response=result)))
        elif value['type'] == 'control_response':
            item = waiting.get(value['response']['request_id'])
            if item: item[1] = value['response']['response']; item[0].set()
        else:
            take(value['message']['content'][0]['text'], identity)
            threading.Thread(target=work, args=(value['message']['content'][0]['text'],), daemon=True).start()
else:
    state = dict(id=None, turn=0, terminals=[])
    def ask():
        waiting['7'] = [threading.Event(), None]
        send(dict(id=7, method='item/commandExecution/requestApproval', params=dict(threadId=state['id'], turnId='t', itemId='i', command='rm -rf build ' + os.environ.get('CX_TEST_SECRET', ''), reason='Clean the build')))
        waiting['7'][0].wait(20); return (waiting['7'][1] or {}).get('decision', '')
    def work(prompt):
        if 'background' in prompt:
            state['terminals'] = [dict(itemId='job', command='sleep 300')]
        item = lambda kind, value: send(dict(method='item/' + kind, params=dict(threadId=state['id'], item=value)))
        turn(prompt, state['id'], lambda t: item('completed', dict(type='agentMessage', id='m', text=t, questions=None)),
             lambda s: item('started', dict(type='commandExecution', id='c', command=f"/usr/bin/bash -lc '{s}'")), ask,
             lambda status: send(dict(method='turn/completed', params=dict(threadId=state['id'], turn=dict(id='turn', status=status)))), lambda: None)
    for line in sys.stdin:
        value = json.loads(line); method = value.get('method')
        if method is None:
            waiting[str(value['id'])][1] = value.get('result'); waiting[str(value['id'])][0].set()
        elif method in ('thread/start', 'thread/resume'):
            state['id'] = value['params'].get('threadId') or str(uuid.uuid4())
            model = value['params'].get('model', model)
            send(dict(id=value['id'], result=dict(thread=dict(id=state['id']), model=model, reasoningEffort=effort)))
        elif method == 'model/list':
            second = value['params'].get('cursor') == 'second'
            data = [dict(id=name, displayName=name, defaultReasoningEffort=None if name == 'simple' else 'low',
                         supportedReasoningEfforts=[] if name == 'simple' else [dict(reasoningEffort=l) for l in levels])
                    for name in (models[20:] if second else models[:20])]
            send(dict(id=value['id'], result=dict(data=data+[dict(id='hidden', hidden=True)], nextCursor=None if second else 'second')))
        elif method == 'thread/settings/update':
            if value['params']['model'] == 'restricted':
                send(dict(id=value['id'], error=dict(message='Model unavailable')))
                continue
            model, effort = value['params']['model'], value['params']['effort']
            send(dict(id=value['id'], result={}))
            send(dict(method='thread/settings/updated', params=dict(threadId=state['id'], threadSettings=dict(model=model, effort=effort))))
        elif method == 'thread/backgroundTerminals/list':
            send(dict(id=value['id'], result=dict(data=state['terminals'], nextCursor=None)))
        elif method == 'turn/start':
            send(dict(id=value['id'], result=dict(turn=dict(id='turn')))); send(dict(method='turn/started', params=dict(threadId=state['id'], turn=dict(id='turn'))))
            take(value['params']['input'][0]['text'], state['id'])
            threading.Thread(target=work, args=(value['params']['input'][0]['text'],), daemon=True).start()
        elif method == 'turn/steer':
            record('steered', value['params']['input'][0]['text']); send(dict(id=value['id'], result=dict(turnId='turn')))
        elif method == 'turn/interrupt':
            stopped.set(); send(dict(id=value['id'], result=None))
        elif 'id' in value:
            send(dict(id=value['id'], result={}))
