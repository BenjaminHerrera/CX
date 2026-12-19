'use strict';
// Disposable subprocess-only barriers. Loaded only by the initial fixture run.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
if(process.env.CX_JOINT_FAULT==='1'){
 const config=JSON.parse(fs.readFileSync(process.env.CX_JOINT_FIXTURE,'utf8'));
 const program=path.resolve(process.argv[1]||'.'),producer=program===config.watch,consumer=program===config.runtime;
 if(producer||consumer){
  const original={sync:fs.fsyncSync,rename:fs.renameSync,write:process.stdout.write};
  let renamedState=false,lastDelivery=null;
  const read=file=>JSON.parse(fs.readFileSync(file,'utf8'));
  function identity(){const stat=fs.readFileSync('/proc/self/stat','utf8'),fields=stat.slice(stat.lastIndexOf(')')+2).split(' ');return {pid:process.pid,ppid:Number(fields[1]),start:fields[19],boot:fs.readFileSync('/proc/sys/kernel/random/boot_id','utf8').trim()};}
  function receipt(name,data){const file=path.join(config.control,name+'.json'),tmp=file+'.'+crypto.randomUUID();const fd=fs.openSync(tmp,'wx',0o600);try{fs.writeSync(fd,JSON.stringify({identity:identity(),...data})+'\n');original.sync.call(fs,fd);}finally{fs.closeSync(fd);}original.rename.call(fs,tmp,file);}
  function stop(name,data){receipt(name,data);process.kill(process.pid,'SIGSTOP');}
  const matches=row=>row?.event?.event==='changed'&&row.event.target===config.watched;
  fs.renameSync=function(from,to){
   const result=original.rename.call(fs,from,to);
   if(consumer&&to===config.state)renamedState=true;
   if(producer&&to===config.watchState&&lastDelivery&&config.boundary!=='producer'){
    const saved=read(config.watchState);
    if(!saved.queue.some(row=>row.deliveryId===lastDelivery.deliveryId))stop('producer-queue',{delivery:lastDelivery,queue:saved.queue});
   }
   return result;
  };
  fs.fsyncSync=function(fd){
   const result=original.sync.call(fs,fd);let target;try{target=fs.readlinkSync('/proc/self/fd/'+fd);}catch{return result;}
   if(producer&&target===config.spool){
    const records=fs.readFileSync(config.spool,'utf8').trim().split('\n').map(JSON.parse),record=records.at(-1);
    if(record.event==='changed'&&record.target===config.watched){
     lastDelivery=record;
     if(config.boundary==='producer')stop('producer-spool',{delivery:record,queue:read(config.watchState).queue});
    }
   }
   if(consumer&&renamedState&&target===path.dirname(config.state)){
    renamedState=false;const state=read(config.state);
    const pending=state.pending.find(matches),active=state.active?.events?.find(matches);
    const hit=config.boundary==='pending'?pending&&!state.active:config.boundary==='active'?active&&!state.active.pid: false;
    if(hit){receipt('consumer-'+config.boundary,{key:(pending||active).key,state});process.kill(process.pid,'SIGKILL');}
   }
   return result;
  };
  if(producer)process.stdout.write=function(chunk,...args){
   for(const line of String(chunk).trim().split('\n')){let event;try{event=JSON.parse(line);}catch{continue;}if(event.event==='changed'&&event.target===config.watched)receipt('producer-stdout',{delivery:event});}
   return original.write.call(this,chunk,...args);
  };
 }
}
