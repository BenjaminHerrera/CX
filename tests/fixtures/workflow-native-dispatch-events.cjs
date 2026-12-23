// Fixture lifecycle reporting, shared by the actual native driver and offline checks.
function cleanupFailure(value){
  if(value?.allRecordedAbsent===true&&value.childrenReaped===true&&!value.failure&&Array.isArray(value.unresolvedVisibility)&&value.unresolvedVisibility.length===0)return null;
  const reason=String(value?.failure||'unverified process/visibility cleanup').replace(/[^A-Za-z0-9 /_-]/g,'').slice(0,100);
  return Error('Native fixture supervisor cleanup failed: '+reason);
}
function exitFailure({code,signal,expectedStop,cleanup}){
  if(!expectedStop)return Error('Native fixture supervisor exited unexpectedly (code '+code+', signal '+signal+')');
  return code===0&&signal===null?cleanupFailure(cleanup):Error('Native fixture supervisor exit failed (code '+code+', signal '+signal+')');
}
function monitor(child,{isStopping,fail,closed}){
  let cleanup;
  child.on('error',fail);
  child.on('close',(code,signal)=>{const error=exitFailure({code,signal,expectedStop:isStopping(),cleanup});if(error)fail(error);closed({code,signal});});
  return value=>{cleanup=value;const error=cleanupFailure(value);if(error)fail(error);};
}
async function check(){
  const assert=require('node:assert/strict'),{spawn}=require('node:child_process');
  const clean={allRecordedAbsent:true,childrenReaped:true,failure:null,unresolvedVisibility:[]};
  assert.equal(cleanupFailure(clean),null);
  for(const value of [undefined,{...clean,failure:'PermissionError'},{...clean,allRecordedAbsent:false},{...clean,childrenReaped:false},{...clean,unresolvedVisibility:[{pid:1,birth:'2'}]},{...clean,unresolvedVisibility:null}])assert(cleanupFailure(value));
  assert.equal(exitFailure({code:0,signal:null,expectedStop:true,cleanup:clean}),null);
  for(const value of [{code:0,signal:null,expectedStop:false,cleanup:clean},{code:1,signal:null,expectedStop:true,cleanup:clean},{code:null,signal:'SIGTERM',expectedStop:true,cleanup:clean},{code:0,signal:null,expectedStop:true,cleanup:undefined}])assert(exitFailure(value));
  for(const kind of ['early-exit','bad-cleanup','expected-stop']){
    const payload=kind==='bad-cleanup'?{...clean,failure:'PermissionError'}:clean;
    const script=kind==='early-exit'?'process.exit(0)':"console.log(JSON.stringify("+JSON.stringify(payload)+"));"+(kind==='bad-cleanup'?'setTimeout(()=>process.exit(1),10000);':'');
    const child=spawn(process.execPath,['-e',script],{stdio:['ignore','pipe','ignore']}),start=performance.now();let error,receive,resolveClosed;
    const done=new Promise(resolve=>{resolveClosed=resolve;});
    receive=monitor(child,{isStopping:()=>kind==='expected-stop',fail:value=>{error ||= value;},closed:resolveClosed});
    let buffer='';child.stdout.setEncoding('utf8');child.stdout.on('data',part=>{buffer+=part;if(buffer.includes('\n')){receive(JSON.parse(buffer.trim()));buffer='';}});
    try{
      if(kind==='bad-cleanup'){
        while(!error&&performance.now()-start<2000)await new Promise(resolve=>setTimeout(resolve,10));
        assert(error?.message.includes('PermissionError'),'Cleanup failure must surface before process exit');
        assert.equal(child.exitCode,null);child.kill('SIGTERM');
      }
      await Promise.race([done,new Promise((_,reject)=>{const timer=setTimeout(()=>reject(Error('Supervisor reporting regression timed out')),3000);timer.unref();})]);
      assert(performance.now()-start<3000);
      if(kind==='expected-stop')assert.equal(error,undefined);else assert(error);
    }finally{if(child.exitCode===null&&child.signalCode===null){child.kill('SIGKILL');await done;}}
  }
  console.log('PASS supervisor lifecycle decisions and prompt exit/cleanup reporting (no native CLI)');
}
module.exports={cleanupFailure,exitFailure,monitor,check};
