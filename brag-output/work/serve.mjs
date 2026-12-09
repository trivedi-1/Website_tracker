import http from 'node:http'; import fs from 'node:fs'; import path from 'node:path';
const work = path.dirname(new URL(import.meta.url).pathname), web = path.join(work,'../../dashboard/web');
const NOW = '2026-12-07 11:02:00';
const logos = {nw:['NW','#237ABF'], co:['CF','#c2571a'], fb:['FB','#6a4bc4'], tw:['TW','#14806a']};
const S = [
 ['billing','Northwind Billing Portal','Northwind Gas','billing.northwind.example','nw','login',412],
 ['care','Northwind Customer Care','Northwind Gas','care.northwind.example','nw','login',538],
 ['site','Contoso Corporate Website','Contoso Foods','www.contoso.example','co','content',286],
 ['sales','Contoso Field Sales','Contoso Foods','sales.contoso.example','co','login',655],
 ['admin','Fabrikam Admin','Fabrikam','admin.fabrikam.example','fb','login',471],
 ['vendor','Fabrikam Vendor Desk','Fabrikam','vendor.fabrikam.example','fb','login',603],
 ['web','Tailwind Website','Tailwind Traders','www.tailwind.example','tw','content',334],
 ['dealer','Tailwind Dealer Portal','Tailwind Traders','dealer.tailwind.example','tw','login',522],
 ['hr','Contoso HR Desk','Contoso Foods','hr.contoso.example','co','login',447],
];
const pad=n=>String(n).padStart(2,'0');
const balls=(ms,n)=>Array.from({length:n},(_,i)=>{const h=n-1-i; const d=new Date(2026,11,7,11,0); d.setMinutes(d.getMinutes()-h*30);
  return {t:`${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:00`,s:'online',ms:ms+((i*37)%90)-45,code:200};});
const sites = S.map(([table,name,org,host,l,check,ms])=>({table,name,org,url:`https://${host}/`,logo:l+'.svg',logo_bg:'#ffffff',check,state:'online',total:1440,
  day:{checks:48,uptime:100,avg_ms:ms}, balls:balls(ms,30),
  last:{checked_at:'2026-12-07 11:00:00',response_ms:ms,check2_ok:1,check2_detail:check==='login'?'http=400 msg=Invalid User.':'Expected text found',homepage_ok:1,http_code:200,http_reason:'OK',check2_ms:210}}));
const json=(r,o)=>{r.writeHead(200,{'Content-Type':'application/json'});r.end(JSON.stringify(o));};
const type={'.html':'text/html','.js':'text/javascript','.css':'text/css','.woff2':'font/woff2','.svg':'image/svg+xml'};
export function start(port){ return new Promise(ok=>{ const srv=http.createServer((q,r)=>{
  const u=q.url.split('?')[0];
  if(u==='/api/overview') return json(r,{generated_at:NOW,slow_ms:1500,db_exists:true,sites});
  if(u.startsWith('/api/site/')){const s=sites.find(x=>x.table===u.split('/')[3]); const k={checks:48,uptime:100};
    if(s.table==='care'){ const series=balls(538,96).map((b,i)=>i>=40&&i<=43?{...b,s:'down',ms:null,code:502}:(i>=66&&i<=68?{...b,s:'slow',ms:1620+(i-66)*60}:{...b,ms:b.ms+((i*53)%140)-70}));
      return json(r,{site:s,generated_at:NOW,slow_ms:1500,last:s.last,kpi:{day:k,week:{checks:336,uptime:98.81},month:{checks:1440,uptime:99.72},avg_ms:561,p95_ms:812,range_checks:96},series,balls:series.slice(-60),
        incidents:[{ongoing:false,start:series[40].t,end:series[44].t,reason:'HTTP 502 Bad Gateway',http_code:502,checks:4,duration_s:7200}],
        recent:series.slice(-12).reverse().map(p=>({checked_at:p.t,status:'ONLINE',response_ms:p.ms,http_code:200,check2_ok:1,check2_type:'login',check2_detail:'http=400 msg=Invalid User.',email_status:'sent'}))}); }
    return json(r,{site:s,generated_at:NOW,slow_ms:1500,last:s.last,kpi:{day:k,week:{checks:336,uptime:100},month:{checks:1440,uptime:100},avg_ms:412,p95_ms:640,range_checks:336},series:balls(412,60),balls:balls(412,60),incidents:[],recent:[]});}
  if(u.startsWith('/api/rows/')){ const rows=balls(538,25).reverse().map((b,i)=>{const bad=i===9||i===10;
      return {id:1440-i,checked_at:b.t,status:bad?'OFFLINE':'ONLINE',state:bad?'down':'online',http_code:bad?502:200,http_reason:bad?'Bad Gateway':'OK',response_ms:b.ms,check2_ok:bad?0:1,check2_type:'login',check2_detail:bad?'Login service unavailable':'http=400 msg=Invalid User.',error:bad?'HTTP 502':null,email_status:'sent'};});
    return json(r,{total:1440,rows,page:1,pages:58,size:25,slow_ms:1500}); }
  if(u.startsWith('/api/manual')) return json(r,{runs:[],active:[]});
  if(u.startsWith('/logos/')){const [t,c]=logos[u.slice(7,-4)]||['?','#888']; r.writeHead(200,{'Content-Type':'image/svg+xml'});
    return r.end(`<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="${c}"/><text x="32" y="42" text-anchor="middle" font-family="sans-serif" font-weight="700" font-size="27" fill="#fff">${t}</text></svg>`);}
  if(u==='/app.html'){ let h=fs.readFileSync(path.join(web,'index.html'),'utf8');
    h=h.replace('<link rel="stylesheet"',`<script>window.setInterval=()=>0;window.EventSource=undefined;Date.now=()=>new Date(2026,11,7,11,2,0).getTime();localStorage.setItem("theme","dark")</script><link rel="stylesheet"`)
       .replace('</head>','<style>*{transition:none!important}::-webkit-scrollbar{display:none}</style></head>');
    r.writeHead(200,{'Content-Type':'text/html'}); return r.end(h);}
  const f = ['/video.html','/email.html'].includes(u) ? path.join(work,u) : path.join(web,path.normalize(u));
  fs.readFile(f,(e,b)=>{ if(e){r.writeHead(404);return r.end();} r.writeHead(200,{'Content-Type':type[path.extname(f)]||'application/octet-stream'}); r.end(b);});
 }); srv.listen(port,'127.0.0.1',()=>ok(srv)); }); }
