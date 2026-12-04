// Cloudflare Pages Function：处理所有 /api/* 与 /subscription.json、/m3u
// 由原 Worker 逻辑适配而来，KV 通过 context.env.IPTV_KV 访问
// 敏感凭据（ADMIN_PASSWORD / JWT_SECRET）仅从 context.env 读取，仓库不含明文。
const KV_KEY = 'channels';
const COOKIE = 'iptv_auth';

const json = (data, status = 200, headers = {}) =>
  new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json; charset=utf-8', ...headers } });
const text = (s, status = 200, ct = 'text/plain; charset=utf-8') =>
  new Response(s, { status, headers: { 'Content-Type': ct } });

function b64urlEncode(str){const b=new TextEncoder().encode(str);let s='';b.forEach(x=>s+=String.fromCharCode(x));return btoa(s).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');}
function b64urlDecode(str){str=str.replace(/-/g,'+').replace(/_/g,'/');while(str.length%4)str+='=';return new TextDecoder().decode(Uint8Array.from(atob(str),c=>c.charCodeAt(0)));}
async function sign(data,secret){const k=await crypto.subtle.importKey('raw',new TextEncoder().encode(secret),{name:'HMAC',hash:'SHA-256'},false,['sign']);return b64urlEncode(String.fromCharCode(...new Uint8Array(await crypto.subtle.sign('HMAC',k,new TextEncoder().encode(data)))));}
async function makeToken(env){const p=b64urlEncode(JSON.stringify({exp:Date.now()+7*86400000}));return p+'.'+await sign(p,env.JWT_SECRET);}
async function verifyToken(t,env){if(!t||!t.includes('.'))return false;const[p,s]=t.split('.');if(await sign(p,env.JWT_SECRET)!==s)return false;try{return JSON.parse(b64urlDecode(p)).exp>Date.now();}catch{return false;}}
function getCookie(req,n){const c=req.headers.get('Cookie')||'';const m=c.match(new RegExp('(?:^|; )'+n+'=([^;]+)'));return m?decodeURIComponent(m[1]):null;}
async function isAuthed(req,env){return verifyToken(getCookie(req,COOKIE),env);}

async function getKV(env){const raw=await env.IPTV_KV.get(KV_KEY,'text');if(!raw)return[];try{return JSON.parse(raw);}catch{return[];}}
async function saveKV(env,list){await env.IPTV_KV.put(KV_KEY,JSON.stringify(list));}

function toM3U(list){const lines=['#EXTM3U'];let last=null;const rank=g=>g==='央视'?0:g==='卫视'?1:2;const sorted=[...list].sort((a,b)=>rank(a.group||'')-rank(b.group||''));for(const c of sorted){const g=c.group||'未分组';if(g!==last){lines.push('#EXTGRP:'+g);last=g;}lines.push(`#EXTINF:-1 tvg-name="${c.name}" group-title="${g}",${c.name}`);lines.push(c.url);}return lines.join('\n')+'\n';}

/* ---------------- SSRF 防护：协议白名单 + 内网黑名单 ---------------- */
function isBlockedHost(host){
  const h=String(host||'').toLowerCase().replace(/\.$/,'');
  if(h==='localhost'||h.endsWith('.localhost'))return true;
  if(h==='metadata.google.internal'||h.endsWith('.metadata.google.internal'))return true;
  if(h==='metadata'||h==='instance-data')return true;
  if(h.startsWith('[')){ // IPv6 字面量：保守封禁（含 ::1、fc00::/7、fe80::/10）
    const ip6=h.slice(1,h.indexOf(']')>-1?h.indexOf(']'):undefined);
    if(ip6==='::1'||ip6==='::')return true;
    if(/^f[cd]/i.test(ip6))return true;
    if(/^fe[89ab]/i.test(ip6))return true;
    return true;
  }
  const m=h.match(/^(\d+)\.(\d+)\.(\d+)\.(\d+)$/);
  if(m){
    const a=+m[1],b=+m[2];
    if(a===127)return true;                    // 127.0.0.0/8 环回
    if(a===10)return true;                     // 10.0.0.0/8
    if(a===172&&b>=16&&b<=31)return true;      // 172.16.0.0/12
    if(a===192&&b===168)return true;           // 192.168.0.0/16
    if(a===169&&b===254)return true;           // 169.254.0.0/16 链路本地/云元数据
    if(a===0)return true;                      // 0.0.0.0/8
    if(a===100&&b>=64&&b<=127)return true;     // 100.64.0.0/10 CGNAT
    if(a===192&&b===0)return true;             // 192.0.0.0/24 保留
    if(a>=224)return true;                     // 组播/保留
    return false;
  }
  return false; // 普通公网域名放行
}
function safeUrl(raw){
  let u;try{u=new URL(String(raw));}catch{return null;}
  if(u.protocol!=='http:'&&u.protocol!=='https:')return null; // 仅 http/https
  if(u.username||u.password)return null;                      // 禁止 URL 内嵌凭据（@ 混淆）
  if(isBlockedHost(u.hostname))return null;
  return u;
}
const BLOCKED={ok:false,status:0,restricted:true,reason:'blocked'};
const PROBE_UAS=[
  'okhttp/3.14.9',
  'Mozilla/5.0 (Linux; Android 9; TVBox) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/99.0 Mobile Safari/537.36',
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
];
const RESTRICTED_STATUS=new Set([0,403,521,522,523,524,525,526,530]);
async function probe(rawUrl){
  const parsed=safeUrl(rawUrl);
  if(!parsed)return{...BLOCKED,diag:['blocked:unsafe-url']};
  const target=parsed.toString();
  const diag=[];const statuses=[];
  for(const ua of PROBE_UAS){
    const ctl=new AbortController();const t=setTimeout(()=>ctl.abort(),3000);
    try{
      let cur=target,r=null;
      // redirect:'manual' + 每跳复检，禁止跨协议/内网重定向（最多 3 跳）
      for(let hop=0;hop<=3;hop++){
        r=await fetch(cur,{method:'GET',headers:{'Range':'bytes=0-1023','User-Agent':ua},signal:ctl.signal,redirect:'manual'});
        if(r.status>=300&&r.status<400){
          const loc=r.headers.get('Location');
          if(!loc){r=null;break;}
          let next;try{next=safeUrl(new URL(loc,cur).toString());}catch{next=null;}
          if(!next){r=null;break;}
          cur=next.toString();continue;
        }
        break;
      }
      if(!r){statuses.push(0);diag.push(ua.slice(0,10)+':blocked');continue;}
      let body='';try{body=(await r.text()).slice(0,4096);}catch(_){}
      statuses.push(r.status);
      diag.push(ua.slice(0,10)+':'+r.status+(body.indexOf('#EXTM3U')>=0?':m3u8':''));
      const ok=(r.status>=200&&r.status<300)||r.status===304||/#EXTM3U/.test(body)||/#EXTINF/.test(body);
      if(ok)return{ok:true,status:r.status,ua,diag,restricted:false};
    }catch(e){statuses.push(0);diag.push(ua.slice(0,10)+':'+(e&&e.name?e.name:'ERR'));}
    finally{clearTimeout(t);}
  }
  const restricted=statuses.length>0&&statuses.every(s=>RESTRICTED_STATUS.has(s));
  return{ok:false,status:statuses.find(s=>s!==0)||0,diag,restricted};
}

export async function onRequest(context){
  const {request,env}=context;
  const url=new URL(request.url);
  const path=url.pathname;
  const method=request.method;
  try{
    if(path==='/'||path==='/index.html') return context.next();
    // S6 收敛：订阅权威源统一为 GitHub raw channels.m3u（单源）；/m3u 仅保留作面板兼容，订阅不再指向它
    // FongMi 见 urls 字段即走 Depot 分支并忽略外层 lives，故 urls[0] 指向自建 vod.json（无 urls、含 sites+lives）
    // Depot 是 {url,name} 对象结构（Gson 按 List<Depot> 解析，字符串会在 $[0] 报 Expected BEGIN_OBJECT but was STRING）
    if(path==='/subscription.json') return json({name:'IPTV聚合订阅',description:'运营级 · 央视CCTV1-17全覆盖 · 卫视多线路冗余 · 4K优先',urls:[{url:'https://gh.962528.xyz/https://raw.githubusercontent.com/songyouxi/IPTV-SOURCE/main/configs/vod.json',name:'IPTV点播'}],lives:[{name:'央视卫视直播',type:3,url:'https://gh.962528.xyz/https://raw.githubusercontent.com/songyouxi/IPTV-SOURCE/main/sources/channels.m3u',searchable:1,channels:[]}]},200,{'Access-Control-Allow-Origin':'*'});
    if(path==='/m3u') return text(toM3U(await getKV(env)),200,'application/vnd.apple.mpegurl; charset=utf-8');
    if(path==='/api/login'&&method==='POST'){const b=await request.json().catch(()=>({}));if(env.ADMIN_PASSWORD&&b.password===env.ADMIN_PASSWORD){const secureFlag=url.protocol==='https:'?'Secure; ':'';return json({ok:true},200,{'Set-Cookie':`${COOKIE}=${encodeURIComponent(await makeToken(env))}; Path=/; HttpOnly; ${secureFlag}SameSite=Lax; Max-Age=604800`});}return json({ok:false,error:'密码错误'},401);}
    if(path==='/api/logout') return json({ok:true},200,{'Set-Cookie':`${COOKIE}=; Path=/; Max-Age=0`});
    if(path.startsWith('/api/')){
      if(!await isAuthed(request,env)) return json({error:'未登录'},401);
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
