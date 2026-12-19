#!/usr/bin/env node
// Native parsed configuration check only: no models, MCP calls or config writes.
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {historyClient} from './cx-codex-resume.mjs';

function reserved(value) {
  return value!==null&&typeof value==='object'&&(
    (value.mcp_servers!==null&&typeof value.mcp_servers==='object'&&Object.hasOwn(value.mcp_servers,'cx_ssh'))||
    Object.values(value).some(reserved));
}
function configuration(args,cwd) {
  const result=[];let directory=cwd;
  for(let index=0;index<args.length;index++){
    const arg=args[index];if(arg==='--')break;
    const equals=arg.indexOf('='),flag=equals>0?arg.slice(0,equals):arg;
    if(['-c','--config','-p','--profile','--enable','--disable'].includes(flag)){
      const value=equals>0?arg.slice(equals+1):args[++index];
      if(value===undefined)throw Error('Cannot verify Codex SSH MCP configuration; check native options.');
      result.push(flag,value);
    }else if(['-C','--cd'].includes(flag)){
      const value=equals>0?arg.slice(equals+1):args[++index];
      if(value===undefined)throw Error('Cannot verify Codex SSH MCP configuration; check native directory options.');
      directory=path.resolve(cwd,value);
    }else if(arg.startsWith('-C')&&arg.length>2)directory=path.resolve(cwd,arg.slice(2));
    else if(arg.startsWith('-c')&&arg.length>2)result.push('-c',arg.slice(2));
  }
  return {config:result,cwd:directory};
}
export async function validate(args,{createClient=historyClient,cwd=process.cwd(),env=process.env}={}) {
  const request=configuration(args,cwd);
  const client=createClient({config:request.config},{env});
  try {
    await client.rpc('initialize',{clientInfo:{name:'cx-workflow-config-check',version:'1'}});
    client.notify('initialized');
    const response=await client.rpc('config/read',{includeLayers:true,cwd:request.cwd});
    if(!response?.config||typeof response.config!=='object'||Array.isArray(response.config)||!Array.isArray(response.layers))throw Error('Unsupported native configuration response.');
    if(reserved(response.config)||response.layers.some(layer=>reserved(layer?.config))){
      throw Object.assign(Error('MCP server cx_ssh is reserved by cx; rename the config entry or remove the override, or use --no-ssh-mcp.'),{reserved:true});
    }
  }catch(error){
    if(error.reserved)throw error;
    throw Error('Cannot verify Codex SSH MCP configuration; check native options, rebuild cx, or use --no-ssh-mcp.');
  }finally {await client.close();}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){try{await validate(process.argv.slice(2));}catch(error){console.error('cx: '+error.message);process.exitCode=1;}}
