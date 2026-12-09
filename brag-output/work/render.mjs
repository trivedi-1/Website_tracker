import {spawn} from 'node:child_process'; import fs from 'node:fs'; import path from 'node:path';
import {start} from './serve.mjs';
const work=path.dirname(new URL(import.meta.url).pathname), FPS=30, DUR=50;
const srv=await start(8766);
const br=spawn('brave-browser',['--headless=new','--remote-debugging-port=9334',`--user-data-dir=${work}/profile2`,'--no-first-run','--hide-scrollbars','--window-size=1920,1080','about:blank'],{stdio:'ignore',detached:true});
let tab; for(let i=0;i<80&&!tab;i++){await new Promise(r=>setTimeout(r,250)); try{tab=(await (await fetch('http://127.0.0.1:9334/json')).json()).find(t=>t.type==='page');}catch{}}
const ws=new WebSocket(tab.webSocketDebuggerUrl); await new Promise(r=>ws.onopen=r);
let id=0; const pend=new Map();
ws.onmessage=e=>{const m=JSON.parse(e.data); if(pend.has(m.id)){pend.get(m.id)(m); pend.delete(m.id);}};
const cdp=(method,params={})=>new Promise((ok,no)=>{const i=++id; pend.set(i,m=>m.error?no(new Error(m.error.message)):ok(m.result)); ws.send(JSON.stringify({id:i,method,params}));});
const js=async x=>{const r=await cdp('Runtime.evaluate',{expression:x,awaitPromise:true,returnByValue:true}); if(r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description); return r.result.value;};
await cdp('Emulation.setDeviceMetricsOverride',{width:1920,height:1080,deviceScaleFactor:1,mobile:false});
await cdp('Page.navigate',{url:'http://127.0.0.1:8766/video.html'}); await new Promise(r=>setTimeout(r,1000));
await js('__ready()');
const shot=async(t,file)=>{await js(`__render(${t}); new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))`); const s=await cdp('Page.captureScreenshot',{format:'png'}); fs.writeFileSync(file,Buffer.from(s.data,'base64'));};
const stills=process.argv.slice(2);
if(stills.length){fs.mkdirSync(`${work}/stills`,{recursive:true}); for(const t of stills) await shot(+t,`${work}/stills/t${t}.png`);}
else{fs.mkdirSync(`${work}/frames`,{recursive:true}); for(let f=+(process.env.START||0);f<FPS*DUR;f++) await shot(f/FPS,`${work}/frames/${String(f).padStart(4,'0')}.png`);}
ws.close(); process.kill(-br.pid); srv.close(); process.exit(0);
