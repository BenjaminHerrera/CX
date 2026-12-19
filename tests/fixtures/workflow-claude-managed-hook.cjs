'use strict';
// Disposable native fixture hook. Persist bounded identity/digest projections only.
const fs=require('node:fs'),path=require('node:path'),{createHash}=require('node:crypto');
function contextBinding(config){
 if(process.env.CX_WORKFLOW_ID||process.env.CX_AGENT!=='claude'||process.env.CX_ACCOUNT!==config.account||process.env.CX_AUTH_MODE!=='api-key'||process.env.CX_WORKFLOW_CONTEXT!==config.context||process.env.CX_WORKFLOW_NATIVE_ADAPTER!==config.adapter||process.env.CLAUDE_CONFIG_DIR!==config.profile)throw Error('Managed owner context changed');
 const profile=fs.realpathSync(config.profile),st=fs.statSync(profile);if(profile!==config.profile||st.uid!==process.getuid())throw Error('Private profile identity changed');
 let pid=process.ppid,native=null;const boot=fs.readFileSync('/proc/sys/kernel/random/boot_id','utf8').trim();
 for(let hop=0;pid>1&&hop<16;hop++){const stat=fs.readFileSync('/proc/'+pid+'/stat','utf8'),tail=stat.slice(stat.lastIndexOf(')')+2).split(' '),exe=fs.realpathSync('/proc/'+pid+'/exe'),uid=fs.statSync('/proc/'+pid).uid;if(exe===config.nativeExecutable){native={pid,birth:tail[19],boot,namespace:fs.readlinkSync('/proc/'+pid+'/ns/pid'),uid,executable:exe};break;}pid=Number(tail[1]);}
 if(!native||native.uid!==process.getuid())throw Error('Managed native ancestry unavailable');
 return {account:process.env.CX_ACCOUNT,authMode:process.env.CX_AUTH_MODE,context:process.env.CX_WORKFLOW_CONTEXT,adapter:process.env.CX_WORKFLOW_NATIVE_ADAPTER,profile:{path:profile,dev:st.dev,ino:st.ino,uid:st.uid},native};
}
const hash=x=>createHash('sha256').update(x).digest('hex');
const uuid=x=>typeof x==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(x);
function project(input,notice){
 if(!uuid(input.session_id)||!['SessionStart','UserPromptSubmit','Stop'].includes(input.hook_event_name))throw Error('Native hook identity/event missing');
 if(input.prompt_id!==undefined&&!uuid(input.prompt_id))throw Error('Invalid native prompt identity');
 const text=input.last_assistant_message;
 return {event:input.hook_event_name,sessionId:input.session_id,promptId:input.prompt_id||null,permissionMode:input.permission_mode||null,stopHookActive:input.stop_hook_active===true,lastAssistantDigest:typeof text==='string'?hash(text):null,promptDigest:typeof input.prompt==='string'?hash(input.prompt):null,exactNoticeInPrompt:typeof notice==='string'&&typeof input.prompt==='string'&&input.prompt.includes(notice),matchedNoticeDigest:typeof notice==='string'&&typeof input.prompt==='string'&&input.prompt.includes(notice)?hash(notice):null};
}
async function main(){
 const [mode,root]=process.argv.slice(2);if(mode!=='audit'||!root)throw Error('Invalid managed fixture audit');
 const config=JSON.parse(fs.readFileSync(path.join(root,'config.json')));if(process.env.CX_CLAUDE_HOOK_PROOF!==config.marker||process.env.HOME!==config.home)throw Error('Wrong fixture context');
 try{fs.closeSync(fs.openSync(path.join(root,'native-boundary'),'wx',0o600));}catch(error){if(error.code!=='EEXIST')throw error;}
 let raw='';for await(const chunk of process.stdin){raw+=chunk;if(Buffer.byteLength(raw)>262144)throw Error('Hook input cap');}
 const input=JSON.parse(raw),ledgerFile=path.join(process.env.CX_WORKFLOW_HOME,config.workflow,'parent-notices.json');if(fs.existsSync(ledgerFile)){const ledger=JSON.parse(fs.readFileSync(ledgerFile));if(ledger.latest)config.notice=ledger.latest.body;}const row={...project(input,config.notice),binding:contextBinding(config)};
 if(input.hook_event_name==='UserPromptSubmit'&&input.prompt===config.origin){
  const peer=require('../../container/cx-workflow-claude-owner.cjs'),common=require('../../container/cx-workflow-parent.cjs'),runtime=path.resolve(__dirname,'../../container/cx-workflow');
  // Read-only readiness polling before exactly one actual public registration call.
  let ready=false;for(let n=0;n<100;n++){const ownerFile=process.env.CX_CLAUDE_PARENT_OWNER;if(ownerFile){const state=common.record(path.join(path.dirname(ownerFile),'owner.json'));if(state.session===input.session_id&&state.activePrompt===input.prompt_id){ready=true;break;}}await new Promise(resolve=>setTimeout(resolve,20));}
  if(!ready)throw Error('Product callback origin not ready');
  const dir=common.base(config.workflow),state={id:config.workflow,revision:1,status:'waiting',brief:{task:'Synthetic managed owner delivery',platform:'claude'},identity:require(runtime).captureIdentity('claude'),decisions:''};common.atomic(path.join(dir,'state.json'),state);
  const result=require('node:child_process').spawnSync(process.execPath,[runtime,'parent','register',config.workflow,'--current','--authorize'],{encoding:'utf8',timeout:7000,maxBuffer:262144});
  if(result.status!==0)throw Error('One public current registration failed; never retry');
  const registration=JSON.parse(result.stdout);common.launch(config.workflow,runtime);
  common.atomic(path.join(root,'owner-registration.json'),{registration:registration.id,sessionId:registration.owner.session,originPrompt:registration.owner.originPrompt,ownerFile:registration.owner.file,publicCurrent:true});
 }
 const dir=path.join(root,'events'),file=path.join(dir,row.event+'-'+process.pid+'-'+Date.now()+'.json'),temp=file+'.tmp';fs.writeFileSync(temp,JSON.stringify(row)+'\n',{mode:0o600,flag:'wx'});fs.renameSync(temp,file);
}
module.exports={project,hash,contextBinding};
if(require.main===module)main().catch(()=>{process.stderr.write('FIXTURE_HOOK_REFUSED');process.exitCode=1;});
