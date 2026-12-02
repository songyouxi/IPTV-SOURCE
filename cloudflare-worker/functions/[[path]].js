// Cloudflare Pages Function：处理所有 /api/* 与 /subscription.json、/m3u
// 由原 Worker 逻辑适配而来，KV 通过 context.env.IPTV_KV 访问
const ADMIN_PASSWORD = 'NtPzNGK12cYvFSKq';
const JWT_SECRET = 'HP--pMucutKbsiFTWUy8A7VNVDvjijxiayKziDLtcwI';
const KV_KEY = 'channels';
const COOKIE = 'iptv_auth';

const json = (data, status = 200, headers = {}) =>
  new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json; charset=utf-8', ...headers } });
const text = (s, status = 200, ct = 'text/plain; charset=utf-8') =>
  new Response(s, { status, headers: { 'Content-Type': ct } });

function b64urlEncode(str){const b=new TextEncoder().encode(str);let s='';b.forEach(x=>s+=String.fromCharCode(x));return btoa(s).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');}
function b64urlDecode(str){str=str.replace(/-/g,'+').replace(/_/g,'/');while(str.length%4)str+='=';return new TextDecoder().decode(Uint8Array.from(atob(str),c=>c.charCodeAt(0)));}
async function sign(data,secret){const k=await crypto.subtle.importKey('raw',new TextEncoder().encode(secret),{name:'HMAC',hash:'SHA-256'},false,['sign']);return b64urlEncode(String.fromCharCode(...new Uint8Array(await crypto.subtle.sign('HMAC',k,new TextEncoder().encode(data)))));}
async function makeToken(){const p=b64urlEncode(JSON.stringify({exp:Date.now()+7*86400000}));return p+'.'+await sign(p,JWT_SECRET);}
async function verifyToken(t){if(!t||!t.includes('.'))return false;const[p,s]=t.split('.');if(await sign(p,JWT_SECRET)!==s)return false;try{return JSON.parse(b64urlDecode(p)).exp>Date.now();}catch{return false;}}
function getCookie(req,n){const c=req.headers.get('Cookie')||'';const m=c.match(new RegExp('(?:^|; )'+n+'=([^;]+)'));return m?decodeURIComponent(m[1]):null;}
async function isAuthed(req){return verifyToken(getCookie(req,COOKIE));}

async function getKV(env){const raw=await env.IPTV_KV.get(KV_KEY,'text');if(!raw)return[];try{return JSON.parse(raw);}catch{return[];}}
async function saveKV(env,list){await env.IPTV_KV.put(KV_KEY,JSON.stringify(list));}

function toM3U(list){const lines=['#EXTM3U'];let last=null;const rank=g=>g==='央视'?0:g==='卫视'?1:2;const sorted=[...list].sort((a,b)=>rank(a.group||'')-rank(b.group||''));for(const c of sorted){const g=c.group||'未分组';if(g!==last){lines.push('#EXTGRP:'+g);last=g;}lines.push(`#EXTINF:-1 tvg-name="${c.name}" group-title="${g}",${c.name}`);lines.push(c.url);}return lines.join('\n')+'\n';}
const PROBE_UAS=[
  'okhttp/3.14.9',
  'Mozilla/5.0 (Linux; Android 9; TVBox) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/99.0 Mobile Safari/537.36',
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
];
const RESTRICTED_STATUS=new Set([0,403,521,522,523,524,525,526,530]);
async function probe(url){const diag=[];const statuses=[];for(const ua of PROBE_UAS){const ctl=new AbortController();const t=setTimeout(()=>ctl.abort(),3000);try{const r=await fetch(url,{method:'GET',headers:{'Range':'bytes=0-1023','User-Agent':ua},signal:ctl.signal,redirect:'follow'});let body='';try{body=(await r.text()).slice(0,4096);}catch(_){}statuses.push(r.status);diag.push(ua.slice(0,10)+':'+r.status+(body.indexOf('#EXTM3U')>=0?':m3u8':''));const ok=(r.status>=200&&r.status<300)||r.status===304||/#EXTM3U/.test(body)||/#EXTINF/.test(body);if(ok)return{ok:true,status:r.status,ua,diag,restricted:false};}catch(e){statuses.push(0);diag.push(ua.slice(0,10)+':'+(e&&e.name?e.name:'ERR'));}finally{clearTimeout(t);}}const restricted=statuses.length>0&&statuses.every(s=>RESTRICTED_STATUS.has(s));return{ok:false,status:statuses.find(s=>s!==0)||0,diag,restricted};}

export async function onRequest(context){
  const {request,env}=context;
  const url=new URL(request.url);
  const path=url.pathname;
  const method=request.method;
  try{
    if(path==='/'||path==='/index.html') return context.next();
    if(path==='/subscription.json') return json({name:'IPTV聚合订阅',description:'运营级 · 央视CCTV1-17全覆盖 · 卫视多线路冗余 · 4K优先',urls:[url.origin+'/m3u']},200,{'Access-Control-Allow-Origin':'*'});
    if(path==='/m3u') return text(toM3U(await getKV(env)),200,'application/vnd.apple.mpegurl; charset=utf-8');
    if(path==='/api/login'&&method==='POST'){const b=await request.json().catch(()=>({}));if(b.password===ADMIN_PASSWORD){return json({ok:true},200,{'Set-Cookie':`${COOKIE}=${encodeURIComponent(await makeToken())}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=604800`});}return json({ok:false,error:'密码错误'},401);}
    if(path==='/api/logout') return json({ok:true},200,{'Set-Cookie':`${COOKIE}=; Path=/; Max-Age=0`});
    if(path.startsWith('/api/')){
      if(!await isAuthed(request)) return json({error:'未登录'},401);
      if(path==='/api/channels'&&method==='GET') return json(await getKV(env));
      if(path==='/api/channels'&&method==='PUT'){const b=await request.json().catch(()=>[]);if(!Array.isArray(b))return json({error:'格式错误'},400);await saveKV(env,b);return json({ok:true,count:b.length});}
      if(path==='/api/channel'&&method==='POST'){const c=await request.json().catch(()=>({}));if(!c.name||!c.url)return json({error:'缺少 name/url'},400);const list=await getKV(env);c.id=c.id||(crypto.randomUUID?crypto.randomUUID():String(Date.now()));list.push(c);await saveKV(env,list);return json({ok:true,channel:c});}
      const mm=path.match(/^\/api\/channel\/([^/]+)$/);
      if(mm){const id=decodeURIComponent(mm[1]);const list=await getKV(env);const idx=list.findIndex(x=>String(x.id)===id);if(idx<0)return json({error:'未找到'},404);if(method==='PUT'){const p=await request.json().catch(()=>({}));list[idx]={...list[idx],...p,id};await saveKV(env,list);return json({ok:true,channel:list[idx]});}if(method==='DELETE'){list.splice(idx,1);await saveKV(env,list);return json({ok:true});}}
      if(path==='/api/probe'&&method==='POST'){const b=await request.json().catch(()=>({}));const list=await getKV(env);const off=Number(b.offset)||0;const targets=b.urls?list.filter(c=>b.urls.includes(c.url)):b.ids?list.filter(c=>b.ids.map(String).includes(String(c.id))):list.slice(off,off+(Number(b.limit)||50));const results=[];for(let i=0;i<targets.length;i+=25){const batch=targets.slice(i,i+25);results.push(...await Promise.all(batch.map(async c=>({id:c.id,url:c.url,...await probe(c.url)}))));}return json({results,total:targets.length,ok:results.filter(x=>x.ok).length});}
      return json({error:'未知接口'},404);
    }
    return context.next();
  }catch(e){return json({error:String(e)},500);}
}
