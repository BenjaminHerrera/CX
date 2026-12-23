// Bounded native RPC transport; the parent receiver issues metadata reads only.
const net=require('node:net');
const {randomBytes,createHash}=require('node:crypto');
const {EventEmitter}=require('node:events');
const MAX=2*1024*1024;
async function connect(address,{signal,timeout=5000}={}) {
  const socket=net.createConnection(address),events=new EventEmitter(),pending=new Map();
  let next=0,buffer=Buffer.alloc(0),fragments=[],fragmentBytes=0,upgraded=false,failed;
  const key=randomBytes(16).toString('base64');
  function fail(error){if(failed)return;failed=error;for(const item of pending.values()){clearTimeout(item.timer);item.reject(error);}pending.clear();socket.destroy();events.emit('wake');}
  function frame(op,payload){
    payload=Buffer.from(payload);if(payload.length>MAX)throw Error('Parent frame exceeds limit');
    const mask=randomBytes(4);let header;
    if(payload.length<126)header=Buffer.from([0x80|op,0x80|payload.length]);
    else if(payload.length<65536){header=Buffer.alloc(4);header[0]=0x80|op;header[1]=0xfe;header.writeUInt16BE(payload.length,2);}
    else{header=Buffer.alloc(10);header[0]=0x80|op;header[1]=0xff;header.writeBigUInt64BE(BigInt(payload.length),2);}
    const data=Buffer.from(payload);for(let i=0;i<data.length;i++)data[i]^=mask[i%4];socket.write(Buffer.concat([header,mask,data]));
  }
  let accept,reject;const ready=new Promise((resolve,no)=>{accept=resolve;reject=no;});
  const timer=setTimeout(()=>{const error=Error('Parent connection timed out');reject(error);fail(error);},timeout);
  const abort=()=>{const error=Error('Parent delivery interrupted');reject(error);fail(error);};
  if(signal?.aborted)abort();else signal?.addEventListener('abort',abort,{once:true});
  socket.once('connect',()=>socket.write('GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: '+key+'\r\nSec-WebSocket-Version: 13\r\n\r\n'));
  socket.on('error',()=>{const error=Error('Parent endpoint disconnected');reject(error);fail(error);});
  socket.on('close',()=>{const error=Error('Parent endpoint closed');reject(error);fail(error);});
  socket.on('data',chunk=>{
    try{
      buffer=Buffer.concat([buffer,chunk]);if(buffer.length>MAX)throw Error('Parent response exceeds limit');
      if(!upgraded){const end=buffer.indexOf('\r\n\r\n');if(end<0){if(buffer.length>8192)throw Error('Parent upgrade exceeds limit');return;}
        const headers=buffer.subarray(0,end).toString(),expected=createHash('sha1').update(key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
        if(!headers.startsWith('HTTP/1.1 101')||!headers.split('\r\n').some(line=>line.toLowerCase().startsWith('sec-websocket-accept:')&&line.slice(line.indexOf(':')+1).trim()===expected))throw Error('Parent WebSocket upgrade rejected');
        buffer=buffer.subarray(end+4);upgraded=true;clearTimeout(timer);accept();
      }
      while(buffer.length>=2){
        const fin=!!(buffer[0]&128),op=buffer[0]&15;let length=buffer[1]&127,offset=2;
        if(buffer[0]&0x70||buffer[1]&128)throw Error('Invalid parent frame');
        if(length===126){if(buffer.length<4)return;length=buffer.readUInt16BE(2);offset=4;}
        else if(length===127){if(buffer.length<10)return;const value=buffer.readBigUInt64BE(2);if(value>BigInt(MAX))throw Error('Parent frame exceeds limit');length=Number(value);offset=10;}
        if(length>MAX)throw Error('Parent frame exceeds limit');if(buffer.length<offset+length)return;
        const payload=buffer.subarray(offset,offset+length);buffer=buffer.subarray(offset+length);
        if(op>=8){if(!fin||length>125)throw Error('Invalid parent control frame');if(op===8){fail(Error('Parent closed connection'));return;}if(op===9)frame(10,payload);else if(op!==10)throw Error('Invalid parent control opcode');continue;}
        if(op!==1&&op!==0||op===0&&!fragments.length||op===1&&fragments.length)throw Error('Invalid parent text fragmentation');
        fragments.push(payload);fragmentBytes+=length;if(fragmentBytes>MAX||fragments.length>128)throw Error('Parent message exceeds limit');if(!fin)continue;
        const row=JSON.parse(Buffer.concat(fragments).toString());fragments=[];fragmentBytes=0;
        if(row.id!=null&&pending.has(row.id)){const item=pending.get(row.id);pending.delete(row.id);clearTimeout(item.timer);row.error?item.reject(Error('Parent native RPC rejected '+item.method)):item.resolve(row.result);}
        else if(row.method&&row.id!=null)throw Error('Unexpected parent server request');
        else if(['turn/started','turn/completed','thread/status/changed','thread/queue/changed'].includes(row.method))events.emit('wake'); // Ignore token/deprecation traffic; never retain parent text or reasoning.
      }
    }catch(error){reject(error);fail(error);}
  });
  try{await ready;}catch(error){clearTimeout(timer);signal?.removeEventListener('abort',abort);throw error;}
  const client={
    call(method,params){if(failed)return Promise.reject(failed);if(pending.size>=4)return Promise.reject(Error('Parent RPC concurrency limit'));
      return new Promise((resolve,no)=>{const id=++next;const deadline=setTimeout(()=>{pending.delete(id);const error=Error('Parent RPC timed out');no(error);fail(error);},timeout);pending.set(id,{resolve,reject:no,timer:deadline,method});frame(1,JSON.stringify({id,method,params}));});},
    wake:events,
    close(){clearTimeout(timer);signal?.removeEventListener('abort',abort);fail(Error('Parent observer closed'));}
  };
  try{await client.call('initialize',{clientInfo:{name:'cx_parent_delivery',version:'1'},capabilities:{experimentalApi:true}});frame(1,JSON.stringify({method:'initialized',params:{}}));return client;}catch(error){client.close();throw error;}
}
module.exports={connect};
