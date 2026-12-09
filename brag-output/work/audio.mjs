import fs from 'node:fs';
const SR=44100, DUR=50, N=SR*DUR, B=0.5;
const L=new Float32Array(N), R=new Float32Array(N);
const f=m=>440*Math.pow(2,(m-69)/12);
let seed=11; const rnd=()=>((seed=(seed*16807)%2147483647)/2147483647)*2-1;
function add(t0,d,fn,g,pan=0){const s=Math.floor(t0*SR), n=Math.floor(d*SR); for(let i=0;i<n&&s+i<N;i++){const v=fn(i/SR,d)*g; L[s+i]+=v*(1-pan); R[s+i]+=v*(1+pan);}}
const env=(t,d,a,r)=>Math.min(1,t/a)*Math.min(1,Math.max(0,(d-t)/r));
const sine=(hz,t)=>Math.sin(2*Math.PI*hz*t);
const pad=(t0,d,m,g,pan)=>add(t0,d,(x,D)=>(sine(f(m),x)+.6*sine(f(m)*1.003,x)+.3*sine(f(m)*.997*2,x)+.12*sine(f(m)*3,x))*env(x,D,.9,1.4),g,pan);
const kick=(t,g=.34)=>add(t,.4,x=>Math.sin(2*Math.PI*(46*x+(120-46)*(1-Math.exp(-x*28))/28))*Math.exp(-x*9),g);
const thump=(t,g=.3)=>add(t,.35,x=>Math.sin(2*Math.PI*(42*x+(80-42)*(1-Math.exp(-x*22))/22))*Math.exp(-x*11),g);
const hat=(t,g=.03,pan=.2)=>{let p=0; add(t,.06,x=>{const n=rnd(),h=n-p;p=n;return h*Math.exp(-x*75);},g,pan);};
const clap=(t,g=.1)=>{let p=0; add(t,.22,x=>{const n=rnd(),h=n-.6*p;p=n;return h*Math.exp(-x*22);},g);};
const bell=(t,m,g,pan=0)=>add(t,1.3,(x,D)=>(sine(f(m),x)+.28*sine(f(m)*2.01,x)+.1*sine(f(m)*4.2,x)*Math.exp(-x*12))*Math.exp(-x*4.2)*env(x,D,.006,.2),g,pan);
const whoosh=(t,d=.9,g=.12)=>{let lp=0; add(t-d,d,(x,D)=>{const k=.01+.28*Math.pow(x/D,2.2); lp+=k*(rnd()-lp); return lp*Math.pow(x/D,1.6)*Math.min(1,(D-x)/.03);},g*6);};
const boom=(t,g=.5,len=3.2)=>{add(t,len,(x,D)=>(sine(38,x)+.5*sine(76,x))*Math.exp(-x*1.4)*env(x,D,.004,.2),g); let lp=0; add(t,1.8,(x)=>{lp+=.08*(rnd()-lp); return lp*Math.exp(-x*3);},g*1.1);};
// ---------- 0-7: the silence
add(0,7.3,(x,D)=>(sine(55,x)+.5*sine(110.4,x)+.25*sine(82.4,x))*env(x,D,2.5,.2)*(1+.12*sine(.25,x)),.075);
[1.5,2,2.5,3,3.5,4].forEach((t,i)=>thump(t,.34));
add(4.5,2.5,(x,D)=>sine(880,x)*env(x,D,.4,.5)*.5,.018);            // flatline tone
add(4.5,2.6,(x,D)=>(sine(41,x)+sine(43.5,x))*env(x,D,.6,.3),.09);   // dread beating
bell(1.0,81,.03,-.3); bell(3.0,76,.035,.3); bell(5.0,69,.03);
whoosh(7,2.0,.16);                                                  // riser into the hit
add(5.0,2.0,(x,D)=>sine(110*Math.pow(4,x/D),x)*Math.pow(x/D,2)*.5,.05);
// ---------- 7: the hit and the reveal
boom(7,.55); bell(7,57,.1,-.2); bell(7,64,.07,.2); bell(7,69,.06);
const CH=[[57,60,64,69],[53,57,60,65],[48,52,55,60],[55,59,62,67]];       // Am F C G
for(let bar=0;bar*2+7<DUR-3;bar++){const t=7+bar*2; if(t>=45) break; const c=CH[bar%4], v=t>=14?.034:.026;
  c.forEach((m,i)=>pad(t,2.3,m+(t>=24?0:0),v,(i-1.5)*.3));
  if(t>=9) add(t,2.2,(x,D)=>(sine(f(c[0]-24),x)+.3*sine(f(c[0]-12),x))*env(x,D,.05,.3),.16);
  if(t>=9) for(let k=0;k<8;k++){const m=c[[0,2,3,2,1,3,2,3][k]]+12, at=t+k*B/2; if(at>=44.9) break; bell(at,m,t>=14?.04:.028,k%2?.5:-.5);}
}
// ---------- drums
for(let t=14;t<33;t+=1) kick(t,t<24?.26:.34);
for(let t=14.5;t<33;t+=.5) hat(t,t<24?.018:.03);
for(let t=15;t<33;t+=2) clap(t,.07);
// ---------- 33: the alert (heart returns, darker)
add(33,2,(x,D)=>(sine(55,x)+sine(58.3,x))*env(x,D,.1,.8),.12);
[33.5,34,34.5].forEach(t=>thump(t,.36)); bell(33.0,60,.08,-.2); bell(33.0,63,.07,.2); bell(33.0,66,.06);
// ---------- 35: inbox
for(let t=35;t<41;t+=1) kick(t,.3);
for(let t=35.5;t<41;t+=.5) hat(t,.03);
for(let t=36;t<41;t+=2) clap(t,.08);
// ---------- 41-45 montage: hits on each card
[41,42,43,44].forEach((t,i)=>{kick(t,.42); clap(t,.12); bell(t,[69,72,76,81][i],.07,(i-1.5)*.3);});
for(let t=41.5;t<45;t+=1) hat(t,.04);
// ---------- 45: resolution
boom(45,.42,4.6); [57,64,69,72,76].forEach((m,i)=>pad(45,5.6,m,.04,(i-2)*.25));
bell(45.2,81,.07,-.2); bell(46.4,76,.05,.2); bell(47.6,84,.045);
// ---------- sfx whooshes into cuts
[14,17.5,24,28.5,33,35,41,45].forEach(t=>whoosh(t,.8,.09));
// ---------- little pings for cards and the ONLINE pill
bell(18.2,81,.06,-.3); bell(19.2,84,.06,.3); bell(22.1,88,.05); bell(22.2,81,.05);
// ---------- reverb (4 combs + 2 allpass per side) and master
function reverb(x,dl,wet){const y=new Float32Array(N); for(const d of dl){const n=Math.floor(d*SR), b=new Float32Array(n); let p=0; for(let i=0;i<N;i++){const o=b[p]; b[p]=x[i]+o*.8; p=(p+1)%n; y[i]+=o*wet;}} return y;}
const rl=reverb(L,[.0297,.0371,.0411,.0437,.061],.075), rr=reverb(R,[.0313,.0389,.0433,.0461,.067],.075);
let peak=0; for(let i=0;i<N;i++){const s=i/SR, fade=Math.min(1,s/.4)*Math.min(1,(DUR-s)/1.0); L[i]=(L[i]+rl[i])*fade; R[i]=(R[i]+rr[i])*fade; peak=Math.max(peak,Math.abs(L[i]),Math.abs(R[i]));}
const g=.85/peak, buf=Buffer.alloc(44+N*4);
buf.write('RIFF',0); buf.writeUInt32LE(36+N*4,4); buf.write('WAVEfmt ',8); buf.writeUInt32LE(16,16); buf.writeUInt16LE(1,20); buf.writeUInt16LE(2,22);
buf.writeUInt32LE(SR,24); buf.writeUInt32LE(SR*4,28); buf.writeUInt16LE(4,32); buf.writeUInt16LE(16,34); buf.write('data',36); buf.writeUInt32LE(N*4,40);
for(let i=0;i<N;i++){buf.writeInt16LE(Math.round(Math.tanh(L[i]*g*1.1)*32000),44+i*4); buf.writeInt16LE(Math.round(Math.tanh(R[i]*g*1.1)*32000),46+i*4);}
fs.writeFileSync('music.wav',buf); console.log('peak',peak);
