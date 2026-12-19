'use strict';
// Disposable native fixture hook. Persist bounded identity/digest projections only.
const fs=require('node:fs'),path=require('node:path'),{createHash}=require('node:crypto');
const hash=x=>createHash('sha256').update(x).digest('hex');
const uuid=x=>typeof x==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(x);
function project(input,notice){
 if(!uuid(input.session_id)||!['SessionStart','UserPromptSubmit','Stop'].includes(input.hook_event_name))throw Error('Native hook identity/event missing');
 if(input.prompt_id!==undefined&&!uuid(input.prompt_id))throw Error('Invalid native prompt identity');
 const text=input.last_assistant_message;
 return {event:input.hook_event_name,sessionId:input.session_id,promptId:input.prompt_id||null,permissionMode:input.permission_mode||null,stopHookActive:input.stop_hook_active===true,lastAssistantDigest:typeof text==='string'?hash(text):null,promptDigest:typeof input.prompt==='string'?hash(input.prompt):null,exactNoticeInPrompt:typeof notice==='string'&&typeof input.prompt==='string'&&input.prompt.includes(notice),matchedNoticeDigest:typeof notice==='string'&&typeof input.prompt==='string'&&input.prompt.includes(notice)?hash(notice):null};
}
async function main(){
 const [mode,root]=process.argv.slice(2);if(!['audit','wait'].includes(mode)||!root)throw Error('Invalid fixture hook invocation');
 const config=JSON.parse(fs.readFileSync(path.join(root,'config.json')));if(process.env.CX_CLAUDE_HOOK_PROOF!==config.marker||process.env.HOME!==config.home)throw Error('Wrong fixture hook context');
 let input='',bytes=0;for await(const chunk of process.stdin){bytes+=chunk.length;if(bytes>262144)throw Error('Hook input cap');input+=chunk;}
 const nativeInput=JSON.parse(input),row=project(nativeInput,config.notice);
 try{fs.closeSync(fs.openSync(path.join(root,'native-boundary'),'wx',0o600));}catch(error){if(error.code!=='EEXIST')throw error;}
 const dir=path.join(root,'events');fs.mkdirSync(dir,{recursive:true,mode:0o700});
 const write=(name,value)=>{const file=path.join(dir,name),temp=path.join(dir,'.'+name+'-'+process.pid);fs.writeFileSync(temp,JSON.stringify(value)+'\n',{mode:0o600,flag:'wx'});fs.renameSync(temp,file);};
 if(mode==='audit'){write(row.event+'-'+process.pid+'-'+Date.now()+'.json',row);return;}
 if(row.event!=='Stop')throw Error('Wait hook must follow native Stop');
 try{fs.closeSync(fs.openSync(path.join(dir,'wait-claim.lock'),'wx',0o600));}catch(error){if(error.code==='EEXIST')return;throw error;}
 write('wait-claimed.json',row);
 const deadline=Date.now()+55000;
 while(Date.now()<deadline){
  if(fs.existsSync(path.join(root,'release.json'))){
   const release=JSON.parse(fs.readFileSync(path.join(root,'release.json')));if(release.marker!==config.marker||release.noticeDigest!==hash(config.notice))throw Error('Invalid fixture release');
   write('wait-released.json',{...row,noticeDigest:release.noticeDigest,exitCode:config.exitCode});
   process.stderr.write(config.notice);process.exitCode=config.exitCode;return;
  }
  await new Promise(resolve=>setTimeout(resolve,50));
 }
 write('wait-expired.json',{...row,expired:true});
}
module.exports={project,hash};
if(require.main===module)main().catch(()=>{process.stderr.write('FIXTURE_HOOK_REFUSED');process.exitCode=1;});
