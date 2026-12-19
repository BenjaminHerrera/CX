// Optional Linux default-daemon binding. Never starts a daemon or reads credentials/history.
const fs=require('node:fs'),path=require('node:path'),childProcess=require('node:child_process');
const {createHash}=require('node:crypto');
const hash=value=>createHash('sha256').update(value).digest('hex');
function refuse(reason){throw Object.assign(Error('Current Codex parent unavailable: '+reason),{currentParent:true});}
function requireValue(value,reason){if(!value)refuse(reason);}
function owned(file,{directory=false,privateMode=false}={}){
  const stat=fs.lstatSync(file);requireValue(stat.uid===process.getuid()&&!stat.isSymbolicLink(), 'native path ownership changed');
  requireValue(directory?stat.isDirectory():stat.isFile(),'native path type changed');requireValue(!(stat.mode&(privateMode?0o077:0o022)),'native path permissions changed');
  return {path:file,dev:stat.dev,ino:stat.ino,size:stat.size,mtime:stat.mtimeMs,ctime:stat.ctimeMs};
}
function privateDirectory(file){const value=owned(file,{directory:true,privateMode:true});requireValue(fs.realpathSync(file)===file,'native directory is not canonical');return {path:file,dev:value.dev,ino:value.ino};}
function json(file){owned(file,{privateMode:true});requireValue(fs.statSync(file).size<=65536,'native record exceeds bound');return JSON.parse(fs.readFileSync(file,'utf8'));}
function packageInfo(home,prior){
  const packages=path.join(home,'packages','app-server-daemon');privateDirectory(packages);privateDirectory(path.join(packages,'releases'));
  const selection=path.join(packages,'current'),link=fs.lstatSync(selection);requireValue(link.isSymbolicLink()&&link.uid===process.getuid(),'dedicated native package selection unavailable');
  const release=fs.realpathSync(selection);requireValue(path.dirname(release)===path.join(packages,'releases'),'native package escaped selected home');privateDirectory(release);
  const manifestPath=path.join(release,'codex-package.json');owned(manifestPath);requireValue(fs.statSync(manifestPath).size<=65536,'native package manifest exceeds bound');
  const bytes=fs.readFileSync(manifestPath),manifest=JSON.parse(bytes);requireValue(manifest.version==='0.178.0'&&manifest.layoutVersion===1&&manifest.entrypoint==='bin/codex','native version/layout not supported for current setup');
  const arch=process.arch==='x64'?'x86_64':process.arch==='arm64'?'aarch64':null;requireValue(arch&&[arch+'-unknown-linux-musl',arch+'-unknown-linux-gnu'].includes(manifest.target),'native package platform mismatch');
  const binary=owned(path.join(release,'bin','codex'));requireValue(binary.size>0&&binary.size<=512*1024*1024,'native binary exceeds bound');let digest;
  if(prior){requireValue(JSON.stringify(binary)===JSON.stringify(prior.binary.metadata)&&/^[a-f0-9]{64}$/.test(prior.binary.sha256||''),'native executable changed');digest=prior.binary.sha256;}
  else{const start=Date.now(),sum=createHash('sha256'),buffer=Buffer.alloc(1024*1024),fd=fs.openSync(binary.path,fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW);try{let size;while((size=fs.readSync(fd,buffer,0,buffer.length,null))){requireValue(Date.now()-start<=5000,'native executable inspection timed out');sum.update(buffer.subarray(0,size));}}finally{fs.closeSync(fd);}digest=sum.digest('hex');requireValue(JSON.stringify(owned(binary.path))===JSON.stringify(binary),'native executable changed during inspection');}
  return {selection:{path:selection,dev:link.dev,ino:link.ino},release,version:manifest.version,target:manifest.target,manifestDigest:hash(bytes),binary:{metadata:binary,sha256:digest}};
}
function inspect(home,processIdentity,prior){
  try{
    requireValue(process.platform==='linux','Linux native process verification required');requireValue(path.isAbsolute(home)&&fs.realpathSync(home)===home,'selected native home unavailable');const homeIdentity=privateDirectory(home);
    const state=path.join(home,'app-server-daemon');privateDirectory(state);const pidFile=path.join(state,'daemon.pid'),native=json(pidFile);
    requireValue(Number.isSafeInteger(native.pid)&&native.pid>1&&native.processIdentity&&native.executableIdentity,'existing native daemon PID record required');
    const daemon=processIdentity(native.pid),self=processIdentity();requireValue(daemon&&!daemon.zombie&&daemon.boot===self.boot&&daemon.namespace===self.namespace,'native daemon is stopped or in another namespace');
    requireValue(native.processIdentity.bootId===daemon.boot&&String(native.processIdentity.startTicks)===daemon.start,'native daemon birth changed');requireValue(fs.statSync('/proc/'+daemon.pid).uid===process.getuid(),'native daemon UID mismatch');
    // Examine only the recorded process; never persist its environment or command text.
    const environment=fs.readFileSync('/proc/'+daemon.pid+'/environ');requireValue(environment.length<=1024*1024,'native process environment exceeds bound');const entries=environment.toString().split('\0');requireValue(entries.includes('CODEX_HOME='+home)&&process.env.HOME&&entries.includes('HOME='+process.env.HOME),'native daemon selected home mismatch');
    const pkg=packageInfo(home,prior?.package),executable=fs.realpathSync('/proc/'+daemon.pid+'/exe');requireValue(executable===pkg.binary.metadata.path,'native daemon executable is not the selected package');const actual=fs.statSync('/proc/'+daemon.pid+'/exe');requireValue(actual.dev===pkg.binary.metadata.dev&&actual.ino===pkg.binary.metadata.ino,'native daemon executable identity mismatch');
    const cmd=fs.readFileSync('/proc/'+daemon.pid+'/cmdline');requireValue(cmd.length<=16384,'native command metadata exceeds bound');const args=cmd.toString().split('\0').filter(Boolean);
    requireValue(fs.realpathSync(args[0])===executable&&args[1]==='app-server'&&args[2]==='--listen'&&args[3]==='unix://','unsupported native daemon mode');const flags=args.slice(4);requireValue(flags.every(flag=>['--managed-daemon','--analytics-default-enabled'].includes(flag))&&new Set(flags).size===flags.length,'unsupported native daemon flags');
    const alias=path.join(home,'app-server-control','app-server-control.sock'),aliasParent=privateDirectory(path.dirname(alias)),link=fs.lstatSync(alias);requireValue(link.isSymbolicLink()&&link.uid===process.getuid(),'native control alias unavailable');
    const shared=path.join(fs.realpathSync('/tmp'),'codex-daemon-'+process.getuid()),canonical=fs.realpathSync(alias);requireValue(canonical===path.join(shared,hash(alias)),'native protected alias mismatch');const socketParent=privateDirectory(shared),socket=fs.lstatSync(canonical);requireValue(socket.isSocket()&&socket.uid===process.getuid(),'native control socket ownership changed');
    requireValue(JSON.stringify(processIdentity(daemon.pid))===JSON.stringify(daemon),'native daemon changed during verification');
    const value={schema:1,home:homeIdentity,daemon,pidRecord:{path:pidFile,digest:hash(fs.readFileSync(pidFile))},package:pkg,alias:{path:alias,dev:link.dev,ino:link.ino,parent:aliasParent},socket:{path:canonical,dev:socket.dev,ino:socket.ino,parent:socketParent}};
    if(prior)requireValue(JSON.stringify(value)===JSON.stringify(prior),'recorded daemon/package/socket binding changed');return value;
  }catch(error){if(error.currentParent)throw error;refuse('existing native daemon metadata missing, unsafe or changed');}
}
function peer(binding,processIdentity){
  inspect(binding.home.path,processIdentity,binding);
  const result=childProcess.spawnSync('python3',['-I','-B',path.join(__dirname,'cx-workflow-parent-peer.py'),binding.socket.path,String(binding.daemon.pid)],{encoding:'utf8',timeout:5000,maxBuffer:4096,env:{PATH:process.env.PATH||'/usr/bin:/bin',LANG:'C.UTF-8'}});
  requireValue(!result.error&&result.status!==null,'Python3 peer verification unavailable; rebuild or select an environment with Python3');
  requireValue(result.status===0&&result.stdout.trim()==='verified','native peer verification mismatch or refused');inspect(binding.home.path,processIdentity,binding);
}
module.exports={inspect,peer};
