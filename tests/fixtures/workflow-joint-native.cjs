'use strict';
// Fake Codex only. No provider client or external transport.
const fs=require('node:fs');
const config=JSON.parse(fs.readFileSync(process.env.CX_JOINT_FIXTURE,'utf8'));
if(process.argv.includes('--version')){console.log('codex joint-restart fixture');process.exit();}
if(process.argv.includes('--help')){console.log('--json resume');process.exit();}
let input='';process.stdin.on('data',chunk=>input+=chunk);process.stdin.on('end',async()=>{
 try{
  const args=process.argv.slice(2),index=args.indexOf('resume'),id=index<0?config.coordinator:args[index+1];
  if(id!==config.coordinator)throw Error('Fixture coordinator changed');
  const marker='Focused handoff:\n',at=input.lastIndexOf(marker);if(at<0)throw Error('Missing fixture handoff');
  const handoff=JSON.parse(input.slice(at+marker.length));
  if(!input.includes('role coordinator.'))throw Error('Unexpected fixture implementer');
  const row={pid:process.pid,id,args,input,events:handoff.events||[],at:new Date().toISOString()};
  const fd=fs.openSync(config.nativeCalls,'a',0o600);try{fs.writeSync(fd,JSON.stringify(row)+'\n');fs.fsyncSync(fd);}finally{fs.closeSync(fd);}
  console.log(JSON.stringify({type:'thread.started',thread_id:id}));
  const policy=JSON.parse(fs.readFileSync(config.policy,'utf8'));
  if(policy.hold&&row.events.length){const end=process.hrtime.bigint()+20000000000n;while(!fs.existsSync(config.releaseNative)){if(process.hrtime.bigint()>=end)throw Error('Fixture native gate timed out');await new Promise(resolve=>setTimeout(resolve,10));}}
  const text=JSON.stringify({action:policy.action,head:config.head,summary:'Retained joint-restart fixture decisions',feedback:''});
  console.log(JSON.stringify({type:'item.completed',item:{type:'agent_message',text}}));
 }catch(error){console.error(error.message);process.exitCode=42;}
});
