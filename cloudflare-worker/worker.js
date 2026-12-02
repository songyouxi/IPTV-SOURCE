/**
 * cloudflare-worker/worker.js
 * IPTV 在线管理面板 + 订阅输出（Cloudflare Worker 单文件）
 *
 * 功能：
 *   - 密码登录（密码在 Worker 环境变量 ADMIN_PASSWORD，签名 cookie）
 *   - 频道 CRUD（KV 存储）：增 / 删 / 改 / 查
 *   - 批量测活（Worker 侧并发探测源可访问性）
 *   - 生成 m3u / TVBOX 订阅（公开，无需登录）
 *   - 内嵌管理面板 HTML（浏览/搜索/分组/测活/编辑/复制订阅）
 *
 * 绑定：
 *   - KV 命名空间：IPTV_KV（变量绑定名）
 *   - 环境变量：ADMIN_PASSWORD（面板密码）、JWT_SECRET（cookie 签名密钥）
 */
const KV_KEY = 'channels';           // KV 中存频道数组的 key
const COOKIE = 'iptv_auth';

/* ---------------- 工具 ---------------- */
const json = (data, status = 200, headers = {}) =>
  new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json; charset=utf-8', ...headers } });
const text = (s, status = 200, ct = 'text/plain; charset=utf-8') =>
  new Response(s, { status, headers: { 'Content-Type': ct } });

function b64urlEncode(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = ''; bytes.forEach(b => bin += String.fromCharCode(b));
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function b64urlDecode(str) {
  str = str.replace(/-/g, '+').replace(/_/g, '/');
  while (str.length % 4) str += '=';
  const bin = atob(str);
  const bytes = Uint8Array.from(bin, c => c.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}
async function sign(data, secret) {
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(secret),
    { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const sig = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(data));
  return b64urlEncode(String.fromCharCode(...new Uint8Array(sig)));
}
async function makeToken(secret, expDays = 7) {
  const payload = b64urlEncode(JSON.stringify({ exp: Date.now() + expDays * 86400000 }));
  return payload + '.' + await sign(payload, secret);
}
async function verifyToken(token, secret) {
  if (!token || !token.includes('.')) return false;
  const [payload, sig] = token.split('.');
  if (await sign(payload, secret) !== sig) return false;
  try { return JSON.parse(b64urlDecode(payload)).exp > Date.now(); } catch { return false; }
}
function getCookie(req, name) {
  const c = req.headers.get('Cookie') || '';
  const m = c.match(new RegExp('(?:^|; )' + name + '=([^;]+)'));
  return m ? decodeURIComponent(m[1]) : null;
}
async function isAuthed(req, env) {
  return verifyToken(getCookie(req, COOKIE), env.JWT_SECRET || 'default-secret-change-me');
}

/* ---------------- KV 数据 ---------------- */
async function getChannels(env) {
  const raw = await env.IPTV_KV.get(KV_KEY, 'text');
  if (!raw) return [];
  try { return JSON.parse(raw); } catch { return []; }
}
async function saveChannels(env, list) {
  await env.IPTV_KV.put(KV_KEY, JSON.stringify(list));
}

/* ---------------- 订阅输出 ---------------- */
function toM3U(list) {
  const lines = ['#EXTM3U'];
  let last = null;
  const groupRank = g => g === '央视' ? 0 : g === '卫视' ? 1 : 2;
  const sorted = [...list].sort((a, b) => groupRank(a.group || '') - groupRank(b.group || ''));
  for (const c of sorted) {
    const g = c.group || '未分组';
    if (g !== last) { lines.push(`#EXTGRP:${g}`); last = g; }
    lines.push(`#EXTINF:-1 tvg-name="${c.name}" group-title="${g}",${c.name}`);
    lines.push(c.url);
  }
  return lines.join('\n') + '\n';
}

/* ---------------- 测活 ---------------- */
async function probe(url) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 6000);
  try {
    const r = await fetch(url, { method: 'GET', headers: { Range: 'bytes=0-512' }, signal: ctl.signal });
    clearTimeout(timer);
    return { ok: r.ok || r.status === 206, status: r.status };
  } catch (e) {
    clearTimeout(timer);
    return { ok: false, status: 0 };
  }
}

/* ---------------- 路由 ---------------- */
async function handleFetch(request, env) {
  const url = new URL(request.url);
    const path = url.pathname;
    const method = request.method;

    try {
      // 公开：m3u 订阅
      if (path === '/m3u' || path === '/channels.m3u') {
        const list = await getChannels(env);
        return text(toM3U(list), 200, 'application/vnd.apple.mpegurl; charset=utf-8');
      }
      // 公开：TVBOX 订阅 JSON
      if (path === '/subscription.json') {
        const origin = url.origin;
        return json({
          name: 'IPTV聚合订阅',
          description: '运营级 · 央视CCTV1-17全覆盖 · 卫视多线路冗余 · 4K优先',
          urls: [origin + '/m3u']
        }, 200, { 'Access-Control-Allow-Origin': '*' });
      }

      // 登录
      if (path === '/api/login' && method === 'POST') {
        const body = await request.json().catch(() => ({}));
        if (body.password === (env.ADMIN_PASSWORD || 'admin')) {
          const token = await makeToken(env.JWT_SECRET || 'default-secret-change-me');
          return json({ ok: true }, 200, {
            'Set-Cookie': `${COOKIE}=${encodeURIComponent(token)}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=604800`
          });
        }
        return json({ ok: false, error: '密码错误' }, 401);
      }
      // 登出
      if (path === '/api/logout') {
        return json({ ok: true }, 200, { 'Set-Cookie': `${COOKIE}=; Path=/; Max-Age=0` });
      }

      // 以下需登录
      if (path.startsWith('/api/')) {
        if (!await isAuthed(request, env)) return json({ error: '未登录' }, 401);

        // 列出频道
        if (path === '/api/channels' && method === 'GET') {
          return json(await getChannels(env));
        }
        // 全量保存（用于导入种子数据）
        if (path === '/api/channels' && method === 'PUT') {
          const body = await request.json().catch(() => []);
          if (!Array.isArray(body)) return json({ error: '格式错误' }, 400);
          await saveChannels(env, body);
          return json({ ok: true, count: body.length });
        }
        // 新增
        if (path === '/api/channel' && method === 'POST') {
          const c = await request.json().catch(() => ({}));
          if (!c.name || !c.url) return json({ error: '缺少 name/url' }, 400);
          const list = await getChannels(env);
          c.id = c.id || (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()));
          list.push(c);
          await saveChannels(env, list);
          return json({ ok: true, channel: c });
        }
        // 改 / 删（按 id）
        const m = path.match(/^\/api\/channel\/([^/]+)$/);
        if (m) {
          const id = decodeURIComponent(m[1]);
          const list = await getChannels(env);
          const idx = list.findIndex(x => String(x.id) === id);
          if (idx < 0) return json({ error: '未找到' }, 404);
          if (method === 'PUT') {
            const patch = await request.json().catch(() => ({}));
            list[idx] = { ...list[idx], ...patch, id };
            await saveChannels(env, list);
            return json({ ok: true, channel: list[idx] });
          }
          if (method === 'DELETE') {
            list.splice(idx, 1);
            await saveChannels(env, list);
            return json({ ok: true });
          }
        }
        // 批量测活
        if (path === '/api/probe' && method === 'POST') {
          const body = await request.json().catch(() => ({}));
          const list = await getChannels(env);
          let targets = body.ids ? list.filter(c => body.ids.includes(String(c.id))) : list.slice(0, 50);
          const results = [];
          for (let i = 0; i < targets.length; i += 8) {
            const batch = targets.slice(i, i + 8);
            const rs = await Promise.all(batch.map(async c => ({ id: c.id, ...(await probe(c.url)) })));
            results.push(...rs);
          }
          return json({ results });
        }
        return json({ error: '未知接口' }, 404);
      }

      // 管理面板页面
      if (path === '/' || path === '/admin') {
        return text(HTML, 200, 'text/html; charset=utf-8');
      }
      return text('Not Found', 404);

    } catch (e) {
      return json({ error: String(e) }, 500);
    }
}

/* classic service-worker 入口：绑定通过全局变量注入 */
addEventListener('fetch', event => {
  const env = {
    IPTV_KV: typeof IPTV_KV !== 'undefined' ? IPTV_KV : null,
    ADMIN_PASSWORD: typeof ADMIN_PASSWORD !== 'undefined' ? ADMIN_PASSWORD : 'admin',
    JWT_SECRET: typeof JWT_SECRET !== 'undefined' ? JWT_SECRET : 'default-secret-change-me',
  };
  event.respondWith(handleFetch(event.request, env));
});

/* ---------------- 内嵌管理面板 ---------------- */
const HTML = `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>IPTV 管理面板</title>
<script src="https://cdn.jsdelivr.net/npm/hls.js@1.5.17/dist/hls.min.js"></script>
<style>
:root{--bg:#0b0f1a;--panel:#131a2b;--line:#26304d;--txt:#e6ecff;--sub:#8ea0c9;--acc:#4f8cff;--ok:#22d3a7;--bad:#ff5c7a}
*{box-sizing:border-box;margin:0;padding:0}body{background:var(--bg);color:var(--txt);font-family:-apple-system,"Microsoft YaHei",sans-serif;padding:20px}
.wrap{max-width:1100px;margin:auto}h1{font-size:20px;margin-bottom:16px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:16px}
input,select,button{font-size:13px;padding:8px 10px;border-radius:7px;border:1px solid var(--line);background:#0e1424;color:var(--txt);outline:none}
input:focus{border-color:var(--acc)}button{cursor:pointer;background:var(--acc);color:#fff;border:none;font-weight:600}
button.ghost{background:transparent;border:1px solid var(--line);color:var(--txt)}button.danger{background:var(--bad)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.row input{flex:1;min-width:120px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:8px;border-bottom:1px solid var(--line);vertical-align:middle}
th{color:var(--sub);font-weight:600}.ok{color:var(--ok)}.bad{color:var(--bad)}
a{color:var(--acc);text-decoration:none}.tools{display:flex;gap:5px}button.sm{padding:4px 8px;font-size:11px}
#login{max-width:360px;margin:80px auto;text-align:center}#login input{width:100%;margin:10px 0}
.muted{color:var(--sub);font-size:12px}.subbox{background:#0e1424;border:1px solid var(--line);padding:10px;border-radius:7px;word-break:break-all;font-size:12px;color:var(--ok)}
#player{position:fixed;inset:0;background:rgba(0,0,0,.94);display:none;flex-direction:column;z-index:100}
#player.show{display:flex}
#player .bar{display:flex;align-items:center;justify-content:space-between;padding:14px 20px;background:linear-gradient(#000,transparent);gap:12px}
#player .bar span{font-size:16px;font-weight:600;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#video{width:100%;max-width:1100px;max-height:78vh;margin:auto;background:#000}
button.play{background:var(--ok);color:#04231b}
</style></head><body>
<div id="login" class="card"><h1>IPTV 管理面板</h1><input id="pw" type="password" placeholder="输入管理密码"><br><button id="loginBtn" style="width:100%">登录</button></div>
<div id="app" class="wrap" style="display:none">
<h1>📺 IPTV 频道管理 <button class="ghost sm" id="logout" style="float:right">登出</button></h1>
<div class="card">
 <div class="muted" style="margin-bottom:8px">TVBOX 订阅地址（填入电视盒子）：</div>
 <div class="subbox" id="subUrl"></div>
 <div class="row" style="margin-top:10px"><button class="ghost" id="copySub">复制订阅地址</button><button class="ghost" id="copyM3u">复制 m3u 地址</button><a id="openM3u" target="_blank" class="muted">打开 m3u ↗</a></div>
</div>
<div class="card">
 <div class="row"><input id="search" placeholder="搜索频道名/分组…" oninput="render()"><select id="groupSel" onchange="render()"><option value="">全部分组</option></select><button id="probeBtn">批量测活</button></div>
 <div class="row"><input id="nName" placeholder="频道名"><input id="nGroup" placeholder="分组"><input id="nUrl" placeholder="m3u8 地址"><button id="addBtn">+ 添加</button></div>
 <div id="stat" class="muted" style="margin-bottom:8px"></div>
 <table><thead><tr><th>频道</th><th>分组</th><th>地址</th><th>状态</th><th>操作</th></tr></thead><tbody id="tb"></tbody></table>
</div>
</div>
<div id="player">
 <div class="bar"><span id="playName">播放</span><button class="ghost" onclick="closePlayer()">关闭 ✕ (Esc)</button></div>
 <video id="video" controls autoplay></video>
</div>
<script>
let DATA=[],authed=false;
const $=id=>document.getElementById(id);
$('subUrl').textContent=location.origin+'/subscription.json';
$('openM3u').href=location.origin+'/m3u';
async function api(p,opt={}){const r=await fetch(p,{credentials:'same-origin',...opt});if(r.status===401){$('app').style.display='none';$('login').style.display='block';throw new Error('未登录')}return r.json()}
$('loginBtn').onclick=async()=>{const r=await api('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:$('pw').value})});if(r.ok){authed=true;$('login').style.display='none';$('app').style.display='block';load()}else alert(r.error||'登录失败')};
$('logout').onclick=async()=>{await api('/api/logout');location.reload()};
$('copySub').onclick=()=>navigator.clipboard.writeText(location.origin+'/subscription.json').then(()=>alert('已复制'));
$('copyM3u').onclick=()=>navigator.clipboard.writeText(location.origin+'/m3u').then(()=>alert('已复制'));
async function load(){DATA=await api('/api/channels');const gs=[...new Set(DATA.map(c=>c.group||'未分组'))].sort();const s=$('groupSel');s.innerHTML='<option value="">全部分组</option>'+gs.map(g=>'<option>'+g+'</option>').join('');render()}
function render(){const kw=$('search').value.toLowerCase(),g=$('groupSel').value;const list=DATA.filter(c=>(!g||(c.group||'未分组')===g)&&(!kw||c.name.toLowerCase().includes(kw)||(c.url||'').toLowerCase().includes(kw)));$('stat').textContent='共 '+DATA.length+' 个频道，显示 '+list.length+' 个';$('tb').innerHTML=list.map(c=>{const st=c._ok===true?'<span class="ok">●可播</span>':c._ok===false?'<span class="bad">●失效</span>':'<span class="muted">○未测</span>';return '<tr><td>'+esc(c.name)+'</td><td>'+esc(c.group||'')+'</td><td class="muted" title="'+esc(c.url)+'">'+esc(c.url).slice(0,45)+'…</td><td>'+st+'</td><td><div class="tools"><button class="sm play" onclick="play('+JSON.stringify(c.name)+','+JSON.stringify(c.url)+')">▶播</button><button class="sm ghost" onclick="edit(\''+c.id+'\')">改</button><button class="sm danger" onclick="del(\''+c.id+'\')">删</button></div></td></tr>'}).join('')}
function esc(s){return String(s||'').replace(/[&<>"]/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[m]))}
let hls=null;
function play(name,url){
  $('playName').textContent=name;
  $('player').classList.add('show');
  const v=$('video');
  if(hls){hls.destroy();hls=null}
  v.pause(); v.src='';
  if(/\.m3u8(\?|$)/i.test(url)){
    if(window.Hls&&Hls.isSupported()){hls=new Hls();hls.loadSource(url);hls.attachMedia(v);v.play().catch(()=>{})}
    else if(v.canPlayType('application/vnd.apple.mpegurl')){v.src=url;v.play().catch(()=>{})}
    else alert('当前浏览器不支持 HLS 播放')
  }else{v.src=url;v.play().catch(()=>{})}
}
function closePlayer(){$('player').classList.remove('show');const v=$('video');v.pause();v.src='';if(hls){hls.destroy();hls=null}}
document.addEventListener('keydown',e=>{if(e.key==='Escape')closePlayer()});
$('addBtn').onclick=async()=>{if(!$('nName').value||!$('nUrl').value){alert('频道名和地址必填');return}await api('/api/channel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:$('nName').value,group:$('nGroup').value,url:$('nUrl').value})});$('nName').value=$('nGroup').value=$('nUrl').value='';load()};
async function edit(id){const c=DATA.find(x=>String(x.id)===id);const name=prompt('频道名',c.name);if(name===null)return;const group=prompt('分组',c.group||'');const url=prompt('地址',c.url);await api('/api/channel/'+encodeURIComponent(id),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,group,url})});load()};
async function del(id){if(!confirm('确认删除？'))return;await api('/api/channel/'+encodeURIComponent(id),{method:'DELETE'});load()};
$('probeBtn').onclick=async()=>{const b=$('probeBtn');b.disabled=true;b.textContent='测活中…';const r=await api('/api/probe',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});const map={};r.results.forEach(x=>map[String(x.id)]=x.ok);DATA.forEach(c=>{if(String(c.id) in map)c._ok=map[String(c.id)]});render();b.disabled=false;b.textContent='批量测活';alert('测活完成')};
// 启动检查登录态
api('/api/channels').then(()=>{authed=true;$('login').style.display='none';$('app').style.display='block';load()}).catch(()=>{});
</script></body></html>`;
