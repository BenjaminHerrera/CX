#!/usr/bin/env python3
"""Finite, same-UID native-owner broker. Incoming identity comes from SO_PEERCRED.
No native histories or provider credentials are read. Requests/inputs stay in memory.
"""
import hashlib, json, os, pathlib, re, socket, stat, struct, sys, threading, time, uuid
MAX = 262144
UUID = re.compile(r"^[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}$")

def birth(pid):
    raw = pathlib.Path(f'/proc/{pid}/stat').read_text(); fields = raw[raw.rfind(')')+2:].split()
    return dict(pid=pid, start=fields[19], parent=int(fields[1]), zombie=fields[0]=='Z',
                namespace=os.readlink(f'/proc/{pid}/ns/pid'), boot=pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                executable=os.path.realpath(f'/proc/{pid}/exe'))

def same(a,b):
    return all(a.get(k)==b.get(k) for k in ('pid','start','namespace','boot')) and not b['zombie']

def read(file):
    st=os.lstat(file)
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode & 0o077 or st.st_size>1048576: raise ValueError('Unsafe owner record')
    return json.loads(pathlib.Path(file).read_text())

def write(file,value):
    temp=str(file)+'.'+str(uuid.uuid4()); fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,'w') as stream: json.dump(value,stream,separators=(',',':')); stream.flush(); os.fsync(stream.fileno())
        os.replace(temp,file); directory=os.open(os.path.dirname(file),os.O_RDONLY)
        try: os.fsync(directory)
        finally: os.close(directory)
    finally:
        if os.path.exists(temp): os.unlink(temp)

def native_peer(pid,config):
    # Nearest CLI wins: an implementation CLI beneath the owner is not its owner.
    for _ in range(64):
        item=birth(pid)
        if item['executable']==config['nativeExecutable']:
            return same(config['native'],item)
        pid=item['parent']
        if pid<=1: return False
    return False

def run(file):
    config=read(file); directory=os.path.dirname(file); socketpath=directory+'/owner.sock'; statefile=directory+'/owner.json'
    st=os.lstat(directory)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077 or os.path.realpath(directory)!=directory: raise ValueError('Unsafe owner directory')
    if len(os.fsencode(socketpath))>103: raise ValueError('Owner socket path exceeds Unix limit')
    server=socket.socket(socket.AF_UNIX); server.bind(socketpath); os.chmod(socketpath,0o600); server.listen(8); server.settimeout(.5)
    write(directory+'/broker.json',dict(process=birth(os.getpid()),socket=dict(dev=os.stat(socketpath).st_dev,ino=os.stat(socketpath).st_ino))); mutex=threading.Lock(); slots=threading.BoundedSemaphore(8)
    def handle(client):
        try:
            client.settimeout(5); pid,uid,_=struct.unpack('3i',client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if uid!=os.getuid(): raise ValueError('Owner peer UID mismatch')
            raw=b''
            while b'\n' not in raw and len(raw)<=MAX:
                part=client.recv(8192)
                if not part: break
                raw+=part
            if len(raw)>MAX or not raw.endswith(b'\n') or raw.count(b'\n')!=1: raise ValueError('Bounded owner request required')
            request=json.loads(raw); operation=request.get('operation'); transport=birth(pid)
            if transport['executable']!=config['pythonExecutable']: raise ValueError('Owner client executable mismatch')
            peer=birth(transport['parent'])
            if peer['executable']!=config['nodeExecutable']: raise ValueError('Owner application peer mismatch')
            with mutex:
                state=read(statefile); before=json.dumps(state,sort_keys=True)
                if state.get('ended'): raise ValueError('Native owner session ended')
                native=birth(config['native']['pid'])
                metadata=os.stat(config['nativeExecutable'])
                if [metadata.st_dev,metadata.st_ino,metadata.st_size,str(metadata.st_mtime_ns)]!=config['nativeMetadata'] or not same(config['native'],native) or native['executable']!=config['nativeExecutable']: raise ValueError('Native owner identity unavailable')
                if time.time()*1000>=config['deadline']: raise ValueError('Owner runtime expired; pending notices retained')
                owner=native_peer(pid,config) if operation in ('current','register','hook') else False
                registration=state.get('registration')
                receiver=False; reg=None
                if registration:
                    reg=read(registration['file'])
                    if reg.get('id')!=registration['id'] or reg.get('owner',{}).get('id')!=config['id']: raise ValueError('Owner registration changed')
                    receiver=bool(reg.get('receiver') and same(reg['receiver'],peer))
                if operation=='current':
                    if not owner or not state.get('session') or state.get('subagents'): raise ValueError('Current owner context unavailable')
                    result=dict(id=config['id'],session=state['session'],originPrompt=state.get('activePrompt'),registered=bool(state.get('registration')),deadline=config['deadline'],binding=config['binding'],native=config['native'],socket=socketpath)
                elif operation=='register':
                    if not owner: raise ValueError('Registration requires native owner ancestry')
                    target=request['file']; workflow=request['workflow']; registration_id=request['registration']
                    if not UUID.fullmatch(workflow or '') or not UUID.fullmatch(registration_id or ''): raise ValueError('Registration UUID unavailable')
                    expected=os.path.join(config['workflowHome'],workflow,'parent.json')
                    batch=os.path.join(config['workflowHome'],'batches',workflow)
                    if os.path.isfile(os.path.join(batch,'state.json')):
                        expected=os.path.join(batch,'parent.json')
                    if target!=expected or os.path.realpath(os.path.dirname(target))!=os.path.dirname(target): raise ValueError('Registration path mismatch')
                    if state.get('subagents'): raise ValueError('Owner registration unavailable during native subagent activity')
                    if registration and (registration['id']!=registration_id or registration['file']!=target):
                        if reg.get('status')!='stopped' or state.get('offer'): raise ValueError('Native owner already registered; stop/recover before retarget')
                    state['registration']=dict(id=registration_id,file=target); result=dict(registered=True)
                elif operation in ('snapshot','offer'):
                    if not receiver: raise ValueError('Receiver process identity mismatch')
                    if os.path.exists(os.path.dirname(registration['file'])+'/parent-stop.json') or reg.get('status') in ('stopped','expired','needs-recovery') or reg.get('revision')!=read(os.path.dirname(registration['file'])+'/state.json').get('revision'): raise ValueError('Receiver stopped or brief changed')
                    if operation=='offer':
                        notice=request['notice']; body=notice['body']
                        if notice.get('workflow')!=reg['workflow'] or notice.get('revision')!=reg['revision'] or len(body.encode())>1000 or hashlib.sha256(body.encode()).hexdigest()!=notice['bodyDigest']: raise ValueError('Invalid notice body')
                        offer=dict(attempt=request['attempt'],noticeId=notice['id'],body=body,bodyDigest=notice['bodyDigest'],registration=registration['id'],phase='offered')
                        if state.get('offer') and state['offer']['attempt']!=offer['attempt']: raise ValueError('Prior notice outcome unresolved')
                        if not state.get('offer'): state['offer']=offer
                    result=dict(session=state.get('session'),offer=state.get('offer'),proof=state.get('proof'))
                elif operation=='settle':
                    if not receiver: raise ValueError('Receiver process identity mismatch')
                    if state.get('lastSettled')!=request.get('attempt'):
                        if not state.get('proof') or state['proof'].get('kind')!='response-observed' or state['proof']['attempt']!=request.get('attempt'): raise ValueError('Response observation unavailable')
                        state['offer']=None; state['proof']=None; state['lastSettled']=request['attempt']
                    result=dict(settled=True)
                elif operation=='hook':
                    if not owner: raise ValueError('Hook native ancestry mismatch')
                    event=request['event']; data=request['input']; session=data.get('session_id'); prompt=data.get('prompt_id')
                    if event not in ('SessionStart','UserPromptSubmit','Stop','wait','waitClaim','SessionEnd','SubagentStart','SubagentStop'): raise ValueError('Unsupported native hook event')
                    expected_event='wait' if event in ('wait','waitClaim') else event
                    argv=pathlib.Path(f"/proc/{peer['pid']}/cmdline").read_bytes().split(b'\0')[:-1]
                    expected=[config['nodeExecutable'],config['hookModule'],'hook',file,expected_event]
                    if argv!=[part.encode() for part in expected]: raise ValueError('Native hook invocation mismatch')
                    if any(data.get(key) for key in ('agent_id','agent_type','teammate_id','team_name')) and event not in ('SubagentStart','SubagentStop'): raise ValueError('Agent callbacks cannot act as owner')
                    if not isinstance(session,str) or not UUID.fullmatch(session) or prompt is not None and (not isinstance(prompt,str) or not UUID.fullmatch(prompt)): raise ValueError('Native session UUID unavailable')
                    if state.get('session') and state['session']!=session:
                        if event=='SessionStart':
                            state['ended']=True; state['unavailable']='native-session-generation-changed'; write(statefile,state)
                        raise ValueError('Native session changed; old launch unavailable')
                    if event=='SessionStart': state['session']=session
                    elif state.get('session')!=session: raise ValueError('SessionStart binding unavailable')
                    if event=='UserPromptSubmit':
                        state['activePrompt']=prompt
                        offer=state.get('offer')
                        if offer and offer['phase']=='emitted' and isinstance(prompt,str) and isinstance(data.get('prompt'),str) and offer['body'] in data['prompt']:
                            state['proof']=dict(kind='submitted',registration=offer['registration'],attempt=offer['attempt'],noticeId=offer['noticeId'],bodyDigest=offer['bodyDigest'],sessionId=session,promptId=prompt)
                    elif event=='Stop':
                        if data.get('stop_hook_active') is True and state.get('proof') and state['proof'].get('promptId')==prompt and state['proof'].get('sessionId')==session:
                            state['proof']['kind']='response-observed'; state['proof']['stopHookActive']=data.get('stop_hook_active') is True
                    elif event=='waitClaim':
                        prior=state.get('waiter')
                        try: prior_alive=bool(prior and same(prior,birth(prior['pid'])))
                        except (FileNotFoundError,ProcessLookupError): prior_alive=False
                        if prior_alive and not same(prior,peer): result=dict(stop=True)
                        else: state['waiter']=peer; result=dict(claimed=True)
                    elif event=='wait':
                        if not state.get('waiter') or not same(state['waiter'],peer): raise ValueError('Waiter ownership changed')
                        if not registration or os.path.exists(os.path.dirname(registration['file'])+'/parent-stop.json') or reg.get('status') in ('stopped','expired','needs-recovery') or reg.get('revision')!=read(os.path.dirname(registration['file'])+'/state.json').get('revision'): result=dict(stop=True)
                        else:
                            offer=state.get('offer')
                            if offer and offer['phase']=='offered':
                                offer['phase']='emitted'; offer['emitter']=peer
                                result=dict(body=offer['body'],attempt=offer['attempt'])
                            else: result=dict(wait=True)
                    elif event=='SubagentStart':
                        agents=state.setdefault('subagents',[]); agent=data.get('agent_id')
                        if not isinstance(agent,str) or len(agent)>128: raise ValueError('Native subagent identity unavailable')
                        if agent not in agents: agents.append(agent)
                        if len(agents)>64:
                            state['ended']=True; state['unavailable']='native-subagent-capacity-exceeded'; write(statefile,state)
                            raise ValueError('Native subagent bound reached; old launch unavailable')
                    elif event=='SubagentStop':
                        state['subagents']=[agent for agent in state.get('subagents',[]) if agent!=data.get('agent_id')]
                    elif event=='SessionEnd': state['ended']=True
                    if event not in ('wait','waitClaim'): result=dict(ok=True)
                else: raise ValueError('Unsupported owner operation')
                if json.dumps(state,sort_keys=True)!=before: write(statefile,state)
            client.sendall(json.dumps(dict(ok=True,result=result),separators=(',',':')).encode()+b'\n')
        except Exception as error:
            # Only authored error classes/messages; never request content or native input.
            message=str(error) if isinstance(error,ValueError) else 'Owner transport unavailable'
            try: client.sendall(json.dumps(dict(ok=False,error=message)).encode()+b'\n')
            except OSError: pass
        finally: client.close(); slots.release()
    try:
        while time.time()*1000<config['deadline']:
            try:
                if not same(config['native'],birth(config['native']['pid'])) or read(statefile).get('ended'): break
                client,_=server.accept()
                if not slots.acquire(False): client.close(); continue
                threading.Thread(target=handle,args=(client,),daemon=True).start()
            except socket.timeout: continue
            except (FileNotFoundError,ProcessLookupError): break
    finally: server.close()

def request(file):
    config=read(file); directory=os.path.dirname(file); endpoint=directory+'/owner.sock'; broker=read(directory+'/broker.json')
    identity=broker['process']; current=birth(identity['pid'])
    if not same(identity,current) or current['executable']!=config['pythonExecutable']: raise ValueError('Owner broker process changed')
    def bound():
        st=os.lstat(endpoint)
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077 or st.st_dev!=broker['socket']['dev'] or st.st_ino!=broker['socket']['ino']: raise ValueError('Owner socket binding changed')
    bound(); raw=sys.stdin.buffer.read(MAX+1)
    if len(raw)>MAX: raise ValueError('Owner request bound exceeded')
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(5); client.connect(endpoint)
        pid,uid,_=struct.unpack('3i',client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if uid!=os.getuid() or pid!=identity['pid'] or not same(identity,birth(pid)): raise ValueError('Owner server peer mismatch')
        bound(); client.sendall(raw); response=b''
        while b'\n' not in response and len(response)<=MAX:
            chunk=client.recv(8192)
            if not chunk: raise ValueError('Owner closed before response; outcome unknown')
            response+=chunk
        if len(response)>MAX: raise ValueError('Owner response bound exceeded')
        sys.stdout.buffer.write(response)

if __name__=='__main__':
    os.umask(0o077)
    try:
        if len(sys.argv)==3 and sys.argv[1]=='--request': request(sys.argv[2])
        elif len(sys.argv)==2: run(sys.argv[1])
        else: raise ValueError('Unsupported owner peer mode')
    except Exception:
        sys.stderr.write('Claude owner peer unavailable; outcome may be unknown.\n'); sys.exit(1)
