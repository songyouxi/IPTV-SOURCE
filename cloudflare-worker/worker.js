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
  if (!secret) return null; // 失败关闭：密钥未配置时绝不签名
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(secret),
    { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const sig = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(data));
  return b64urlEncode(String.fromCharCode(...new Uint8Array(sig)));
}
async function makeToken(secret, expDays = 7) {
  if (!secret) return null; // 失败关闭：无密钥不发 token
  const payload = b64urlEncode(JSON.stringify({ exp: Date.now() + expDays * 86400000 }));
  const s = await sign(payload, secret);
  return s ? payload + '.' + s : null;
}
async function verifyToken(token, secret) {
  if (!secret || !token || !token.includes('.')) return false; // 失败关闭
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
  if (!env.JWT_SECRET) return false; // 失败关闭：密钥未配置一律拒绝
  return verifyToken(getCookie(req, COOKIE), env.JWT_SECRET);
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
// 多 UA 重试：TVBox/okhttp 优先（央视源拒绝默认与 Mozilla UA），任一成功即可播
const PROBE_UAS = [
  'okhttp/3.14.9',
  'Mozilla/5.0 (Linux; Android 9; TVBox) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/99.0 Mobile Safari/537.36',
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
];
// CF 出口受限状态码：网关/TLS 层失败，非源站真实响应，无法判定可播与否
const RESTRICTED_STATUS = new Set([0, 403, 521, 522, 523, 524, 525, 526, 530]);

/* ---------------- SSRF 防护：协议白名单 + 内网黑名单 ---------------- */
function isBlockedHost(host) {
  const h = String(host || '').toLowerCase().replace(/\.$/, '');
  if (h === 'localhost' || h.endsWith('.localhost')) return true;
  if (h === 'metadata.google.internal' || h.endsWith('.metadata.google.internal')) return true;
  if (h === 'metadata' || h === 'instance-data') return true;
  if (h.startsWith('[')) { // IPv6 字面量：保守封禁（::1、fc00::/7、fe80::/10 等）
    return true;
  }
  const m = h.match(/^(\d+)\.(\d+)\.(\d+)\.(\d+)$/);
  if (m) {
    const a = +m[1], b = +m[2];
    if (a === 127) return true;                  // 127.0.0.0/8 环回
    if (a === 10) return true;                   // 10.0.0.0/8
    if (a === 172 && b >= 16 && b <= 31) return true;   // 172.16.0.0/12
    if (a === 192 && b === 168) return true;     // 192.168.0.0/16
    if (a === 169 && b === 254) return true;     // 169.254.0.0/16 链路本地/云元数据
    if (a === 0) return true;                    // 0.0.0.0/8
    if (a === 100 && b >= 64 && b <= 127) return true;  // 100.64.0.0/10 CGNAT
    if (a === 192 && b === 0) return true;       // 192.0.0.0/24 保留
    if (a >= 224) return true;                   // 组播/保留
  }
  return false; // 普通公网域名放行
}
function safeUrl(raw) {
  let u;
  try { u = new URL(String(raw)); } catch (_) { return null; }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') return null; // 仅 http/https
  if (u.username || u.password) return null;                          // 禁止内嵌凭据（@ 混淆）
  if (isBlockedHost(u.hostname)) return null;
  return u;
}
const BLOCKED = { ok: false, status: 0, restricted: true, reason: 'blocked' };
async function probe(rawUrl) {
  const parsed = safeUrl(rawUrl);
  if (!parsed) return { ...BLOCKED, diag: ['blocked:unsafe-url'] };
  const target = parsed.toString();
  const diag = [];
  const statuses = [];
  for (const ua of PROBE_UAS) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 3000);
    try {
      let cur = target, r = null;
      // redirect:'manual' + 每跳复检，禁止跨协议/内网重定向（最多 3 跳）
      for (let hop = 0; hop <= 3; hop++) {
        r = await fetch(cur, {
          method: 'GET',
          headers: { 'Range': 'bytes=0-1023', 'User-Agent': ua },
          signal: ctl.signal,
          redirect: 'manual',
        });
        if (r.status >= 300 && r.status < 400) {
          const loc = r.headers.get('Location');
          let next = null;
          if (loc) { try { next = safeUrl(new URL(loc, cur).toString()); } catch (_) {} }
          if (!next) { r = null; break; }
          cur = next.toString();
          continue;
        }
        break;
      }
      if (!r) { statuses.push(0); diag.push(ua.slice(0, 10) + ':blocked'); continue; }
      let body = '';
      try { body = (await r.text()).slice(0, 4096); } catch (_) {}
      statuses.push(r.status);
      diag.push(ua.slice(0, 10) + ':' + r.status + (body.indexOf('#EXTM3U') >= 0 ? ':m3u8' : ''));
      const ok = (r.status >= 200 && r.status < 300) || r.status === 304
        || /#EXTM3U/.test(body) || /#EXTINF/.test(body);
      if (ok) return { ok: true, status: r.status, ua, diag, restricted: false };
    } catch (e) {
      statuses.push(0);
      diag.push(ua.slice(0, 10) + ':' + (e && e.name ? e.name : 'ERR'));
    } finally {
      clearTimeout(timer);
    }
  }
  // 所有 UA 都倒在网关/TLS 层（或超时）→ 判为出口受限，非源站失效
  const restricted = statuses.length > 0 && statuses.every(s => RESTRICTED_STATUS.has(s));
  return { ok: false, status: statuses.find(s => s !== 0) || 0, diag, restricted };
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
      // S6 收敛：订阅权威源统一为 GitHub raw channels.m3u（单源）；/m3u 仅保留作面板兼容，订阅不再指向它
      if (path === '/subscription.json') {
        return json({
          name: 'IPTV聚合订阅',
          description: '运营级 · 央视CCTV1-17全覆盖 · 卫视多线路冗余 · 4K优先',
          // FongMi 见 urls 字段即走 Depot 分支并忽略外层 lives，故 urls[0] 指向自建 vod.json
          // Depot 是 {url,name} 对象结构（Gson 按 List<Depot> 解析，字符串会在 $[0] 报错）
          // vod.json 无 urls 字段、同时含 sites 与 lives，递归后点播/直播都能拿到
          urls: [{ url: 'https://gh.962528.xyz/https://raw.githubusercontent.com/songyouxi/IPTV-SOURCE/main/configs/vod.json', name: 'IPTV点播' }],
          lives: [
            {
              name: '央视卫视直播',
              type: 3,
              url: 'https://gh.962528.xyz/https://raw.githubusercontent.com/songyouxi/IPTV-SOURCE/main/sources/channels.m3u',
              searchable: 1,
              channels: []
            }
          ]
        }, 200, { 'Access-Control-Allow-Origin': '*' });
      }

      // 登录（失败关闭：凭据未配置时拒绝任何密码）
      if (path === '/api/login' && method === 'POST') {
        if (!env.ADMIN_PASSWORD || !env.JWT_SECRET) {
          return json({ ok: false, error: '服务未配置登录凭据' }, 401);
        }
        const body = await request.json().catch(() => ({}));
        if (body.password === env.ADMIN_PASSWORD) {
          const token = await makeToken(env.JWT_SECRET);
          if (!token) return json({ ok: false, error: '登录不可用' }, 401);
          const secureFlag = url.protocol === 'https:' ? 'Secure; ' : '';
          return json({ ok: true }, 200, {
            'Set-Cookie': `${COOKIE}=${encodeURIComponent(token)}; Path=/; HttpOnly; ${secureFlag}SameSite=Lax; Max-Age=604800`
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
          const off = Number(body.offset) || 0;
          let targets = body.urls
            ? list.filter(c => body.urls.includes(c.url))
            : body.ids
              ? list.filter(c => body.ids.map(String).includes(String(c.id)))
              : list.slice(off, off + (Number(body.limit) || 50));
          const results = [];
          for (let i = 0; i < targets.length; i += 25) {
            const batch = targets.slice(i, i + 25);
            const rs = await Promise.all(batch.map(async c => ({ id: c.id, url: c.url, ...(await probe(c.url)) })));
            results.push(...rs);
          }
          return json({ results, total: targets.length, ok: results.filter(x => x.ok).length });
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
    ADMIN_PASSWORD: typeof ADMIN_PASSWORD !== 'undefined' ? ADMIN_PASSWORD : undefined,
    JWT_SECRET: typeof JWT_SECRET !== 'undefined' ? JWT_SECRET : undefined,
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
th{color:var(--sub);font-weight:600}.ok{color:var(--ok)}.bad{color:var(--bad)}.lim{color:#6db4ff}.opq{color:#ffc857}
.tip{color:var(--sub);font-size:11px;line-height:1.6;margin-top:6px}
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
  <div class="tip" id="probeTip">测活由你的浏览器直连源站（出口为家庭宽带，最准确）；个别源因浏览器CORS限制显示“可达”，以实际播放为准。建议用 http:// 访问本面板以获得最准确的测活结果。</div>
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
function statusHtml(c){if(c._via==='browser-opaque'||c._opaque===true)return '<span class="opq" title="网络可达，但浏览器CORS无法读取内容，以实际播放为准">◐可达·CORS限制</span>';if(c._ok===true)return '<span class="ok">●可播</span>';if(c._restricted===true)return '<span class="lim">ℹ️出口受限·客户端直连</span>';if(c._ok===false)return '<span class="bad">●失效</span>';return '<span class="muted">○未测</span>'}
function render(){const kw=$('search').value.toLowerCase(),g=$('groupSel').value;const list=DATA.filter(c=>(!g||(c.group||'未分组')===g)&&(!kw||c.name.toLowerCase().includes(kw)||(c.url||'').toLowerCase().includes(kw)));$('stat').textContent='共 '+DATA.length+' 个频道，显示 '+list.length+' 个';$('tb').innerHTML=list.map(c=>{const st=statusHtml(c);const i=DATA.indexOf(c);return '<tr><td>'+esc(c.name)+'</td><td>'+esc(c.group||'')+'</td><td class="muted" title="'+esc(c.url)+'">'+esc(c.url).slice(0,45)+'…</td><td>'+st+'</td><td><div class="tools"><button class="sm play" data-act="play" data-i="'+i+'">▶播</button><button class="sm ghost" data-act="test" data-i="'+i+'">测</button><button class="sm ghost" data-act="edit" data-i="'+i+'">改</button><button class="sm danger" data-act="del" data-i="'+i+'">删</button></div></td></tr>'}).join('')}
function esc(s){return String(s||'').replace(/[&<>"]/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[m]))}
// 浏览器直连测活：从用户家庭宽带发起，绕开 Cloudflare 机房出口被源站风控封锁的问题
async function probeClient(url){
  const ctl=new AbortController();
  const timer=setTimeout(()=>ctl.abort(),6000);
  try{
    // 第一步：标准 CORS GET，尝试读取状态码与 body
    try{
      const r=await fetch(url,{method:'GET',mode:'cors',headers:{'Range':'bytes=0-2048'},signal:ctl.signal});
      if(r.status>=200&&r.status<300){
        let body='';try{body=(await r.text()).slice(0,4096)}catch(_){}
        if(body.indexOf('#EXTM3U')>=0||body.indexOf('#EXTINF')>=0||r.status===206){
          return {ok:true,via:'browser',status:r.status};
        }
        // 2xx 但读不到 m3u 标记，仍视为浏览器确认可达可播
        return {ok:true,via:'browser',status:r.status,note:'2xx但无m3u标记'};
      }
      // 非 2xx（如 403/404）→ 视为明确失败
      return {ok:false,via:'browser',status:r.status};
    }catch(corsErr){
      // CORS 失败：退一步用 no-cors 只判网络可达性
      try{
        const r2=await fetch(url,{method:'GET',mode:'no-cors',signal:ctl.signal});
        if(r2&&r2.type==='opaque'){
          return {ok:true,via:'browser-opaque',note:'可达但CORS不可读'};
        }
        return {ok:false,via:'browser',note:'no-cors未返回opaque'};
      }catch(netErr){
        return {ok:false,via:'browser',note:'网络错误或超时'};
      }
    }
  }finally{clearTimeout(timer)}
}
function applyProbe(c,r){
  c._ok=!!r.ok;
  c._via=r.via||'browser';
  c._opaque=r.via==='browser-opaque';
  c._restricted=false; // 前端直连路径不再产生“出口受限”，该状态仅保留给后端兜底
  c._probeStatus=r.status||0;
  return r;
}
$('tb').addEventListener('click',e=>{const btn=e.target.closest('button[data-act]');if(!btn)return;const i=parseInt(btn.getAttribute('data-i'),10);const act=btn.getAttribute('data-act');if(act==='play')play(i);else if(act==='test')testOne(i);else if(act==='edit')edit(i);else if(act==='del')del(i)});
let hls=null;
function play(i){
  const c=DATA[i];if(!c)return;
  const name=c.name,url=c.url;
  $('playName').textContent=name;
  $('player').classList.add('show');
  const v=$('video');
  if(hls){hls.destroy();hls=null}
  v.pause(); v.src='';
  if(/\\.m3u8(\\?|$)/i.test(url)){
    if(window.Hls&&Hls.isSupported()){hls=new Hls();hls.loadSource(url);hls.attachMedia(v);v.play().catch(()=>{})}
    else if(v.canPlayType('application/vnd.apple.mpegurl')){v.src=url;v.play().catch(()=>{})}
    else alert('当前浏览器不支持 HLS 播放')
  }else{v.src=url;v.play().catch(()=>{})}
}
function closePlayer(){$('player').classList.remove('show');const v=$('video');v.pause();v.src='';if(hls){hls.destroy();hls=null}}
document.addEventListener('keydown',e=>{if(e.key==='Escape')closePlayer()});
$('addBtn').onclick=async()=>{if(!$('nName').value||!$('nUrl').value){alert('频道名和地址必填');return}await api('/api/channel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:$('nName').value,group:$('nGroup').value,url:$('nUrl').value})});$('nName').value=$('nGroup').value=$('nUrl').value='';load()};
async function edit(i){const c=DATA[i];if(!c)return;const id=c.id;const name=prompt('频道名',c.name);if(name===null)return;const group=prompt('分组',c.group||'');const url=prompt('地址',c.url);await api('/api/channel/'+encodeURIComponent(id),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,group,url})});load()};
async function del(i){const c=DATA[i];if(!c)return;const id=c.id;if(!confirm('确认删除？'))return;await api('/api/channel/'+encodeURIComponent(id),{method:'DELETE'});load()};
$('probeBtn').onclick=async()=>{
  const b=$('probeBtn');const old=b.textContent;b.disabled=true;
  const targets=DATA.slice();const total=targets.length;const size=12;
  let done=0,ok=0,opaque=0,bad=0;
  try{
    for(let i=0;i<total;i+=size){
      const batch=targets.slice(i,i+size);
      b.textContent='浏览器测活 '+Math.min(i+size,total)+'/'+total+'…';
      const rs=await Promise.all(batch.map(async c=>applyProbe(c,await probeClient(c.url))));
      rs.forEach(r=>{if(r.ok){if(r.via==='browser-opaque')opaque++;else ok++}else bad++});
      done+=batch.length;render();
    }
    render();
    alert('浏览器直连测活完成：可播 '+ok+'，可达·CORS限制 '+opaque+'，失效 '+bad+'。以实际播放为准。');
  }catch(e){
    // 前端整体不可用时的兜底：退回后端 /api/probe（CF 出口，仅供参考）
    alert('浏览器测活异常，已回退后端测活：'+(e&&e.message||e));
    try{
      const r=await api('/api/probe',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({limit:total})});
      (r.results||[]).forEach(x=>{const c=DATA.find(d=>d.url===x.url);if(c){c._ok=!!x.ok;c._restricted=!x.ok&&!!x.restricted;c._via='backend';c._opaque=false}});
      render();
    }catch(e2){alert('后端测活也失败：'+(e2&&e2.message||e2))}
  }finally{b.disabled=false;b.textContent=old}
};
async function testOne(i){
  const c=DATA[i];if(!c)return;
  const r=applyProbe(c,await probeClient(c.url));render();
  let st;
  if(r.ok&&r.via==='browser-opaque')st='可达·CORS限制（以实际播放为准）';
  else if(r.ok)st='可播（浏览器直连，HTTP '+r.status+'）';
  else st='失效（浏览器直连'+(r.status?' HTTP '+r.status:'，网络错误或超时')+'）';
  alert(c.name+'：'+st);
}
// 启动检查登录态
api('/api/channels').then(()=>{authed=true;$('login').style.display='none';$('app').style.display='block';load()}).catch(()=>{});
</script></body></html>`;
