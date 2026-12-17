// Native parsed-config guard and optional actual Codex no-model fixture.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {validate} from '../container/cx-codex-config.mjs';
import {historyClient} from '../container/cx-codex-resume.mjs';
let closed=0,request;
const fake=value=>(config)=>{request=config;return {rpc:async method=>method==='config/read'?value:{},notify(){},close:async()=>{closed++;}};};
await validate(['exec','--profile','selected','-c','sandbox_mode="read-only"','--json','-'],{createClient:fake({config:{developer_instructions:'owner text'},layers:[]})});
assert.deepEqual(request.config,['--profile','selected','-c','sandbox_mode="read-only"']);
for(const value of [{config:{mcp_servers:{cx_ssh:{}}},layers:[]},{config:{profiles:{other:{mcp_servers:{cx_ssh:{}}}}},layers:[]},{config:{},layers:[{config:{mcp_servers:{cx_ssh:{}}}}]}])await assert.rejects(validate([],{createClient:fake(value)}),/reserved/);
await assert.rejects(validate([],{createClient:fake({config:{}})}),/Cannot verify/);
assert.equal(closed,5);
if(process.env.CX_NATIVE_HISTORY==='1'){
  const home=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'cx-codex-config-'));
  const env={PATH:process.env.PATH,HOME:home,CODEX_HOME:home,CODEX_SQLITE_HOME:path.join(home,'sqlite'),DISABLE_AUTOUPDATER:'1',DISABLE_UPDATES:'1'};
  try{
    fs.writeFileSync(path.join(home,'config.toml'),'developer_instructions="Owner instructions remain intact"\n');
    await validate(['exec','--json','-'],{cwd:home,env});
    const client=historyClient({config:[]},{env});
    try{await client.rpc('initialize',{clientInfo:{name:'cx-config-fixture',version:'1'}});client.notify('initialized');const response=await client.rpc('config/read',{includeLayers:false,cwd:home});assert.equal(response.config.developer_instructions,'Owner instructions remain intact');}finally{await client.close();}
    for(const config of ['[mcp_servers.cx_ssh]\ncommand="fixture-never-executed"\n','mcp_servers={"cx_ssh"={command="fixture-never-executed"}}\n','[mcp_servers."cx_\\u0073sh"]\ncommand="fixture-never-executed"\n']){
      fs.writeFileSync(path.join(home,'config.toml'),config);
      await assert.rejects(validate(['exec','--json','-'],{cwd:home,env}),/reserved/);
    }
    fs.writeFileSync(path.join(home,'config.toml'),'');
    await assert.rejects(validate(['exec','-c','mcp_servers.cx_ssh.command="fixture-never-executed"','-'],{cwd:home,env}),/reserved/);
    console.log('ok - actual native parsed config rejects reserved tables, quoted Unicode/inline keys and CLI overrides; owner instructions preserved');
  }finally{fs.rmSync(home,{recursive:true,force:true});}
}else console.log('SKIP actual native config: set CX_NATIVE_HISTORY=1');
console.log('ok - Codex native config guard, profile/policy forwarding, unsupported protocol fails closed');
