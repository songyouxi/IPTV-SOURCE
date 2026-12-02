# Cloudflare Worker · IPTV 在线管理面板

一个单文件 Worker：公开订阅输出 + 密码保护的管理面板 + KV 存储 + 批量测活。

## ✅ 已部署（Cloudflare Pages + Functions + KV）

| 用途 | 地址 |
|---|---|
| 管理面板 | https://iptv.ove520.cc.cd/ |
| TVBOX 订阅 | https://iptv.ove520.cc.cd/subscription.json |
| m3u 播放列表 | https://iptv.ove520.cc.cd/m3u |
| 管理密码 | 见 Cloudflare 后台环境变量（已轮换，仓库不含明文） |

> **实时在线观看**：登录后频道表格每行有绿色「▶播」按钮，点击弹出全屏播放器（hls.js 播 m3u8），Esc 或「关闭」退出。可边管理边预览任意频道。

> 备用域名（pages.dev）：https://iptv-panel-eg8.pages.dev/ ——两个域名都可用，订阅地址会随访问的域名自动生成。

- 项目：`iptv-panel`（Pages），KV 命名空间：`iptv-kv`（`c6648c5504bc4dbaaa3830d7c1be8a4b`）
- 已导入 135 个初始频道，登录/增删改/测活/订阅全链路实测通过
- 部署方式：`wrangler pages deploy pages_dist --project-name=iptv-panel --branch=main`
  - `functions/[[path]].js` 是 Pages Function（API + 订阅路由）
  - `pages_dist/index.html` 是管理面板静态页
  - `wrangler.toml` 只声明 KV 绑定；敏感凭据由 Cloudflare 后台环境变量/Secret 注入（已轮换，仓库不含明文）
- 改密码：进入 Cloudflare Pages 项目 Settings → Environment variables 修改 `ADMIN_PASSWORD`（并按需轮换 `JWT_SECRET`），重新部署生效；切勿把明文写回仓库

## 功能

- 📺 **公开订阅**（无需登录）：`/subscription.json`、`/m3u`
- 🔐 **密码登录**：密码存在环境变量，签名 Cookie
- ✏️ **在线增删改**：频道名/分组/地址，存 Cloudflare KV
- 🩺 **批量测活**：Worker 侧并发探测源可访问性
- 📋 **一键复制订阅地址**：给电视盒子用

---

## 部署步骤（手动，约 5 分钟）

### 1. 创建 KV 命名空间

Cloudflare 控制台 → **Workers & Pages → KV** → **Create a namespace**，名字随意（如 `iptv-kv`）。记下 Namespace ID（暂不用）。

### 2. 创建 Worker

**Workers & Pages → Create application → Create Worker** → 起个名字（如 `iptv-panel`）→ **Deploy**。

进入 Worker → **Edit code**，把本目录 `worker.js` 的全部内容粘贴进去，Deploy。

### 3. 绑定 KV

Worker → **Settings → Variables → KV Namespace Bindings** → Add binding：
- Variable name：`IPTV_KV`（**必须完全一致**）
- KV namespace：选第 1 步建的

### 4. 设置环境变量

Worker → **Settings → Variables → Environment Variables**，添加：

| 变量名 | 值 | 说明 |
|---|---|---|
| `ADMIN_PASSWORD` | 你设的管理密码 | 面板登录密码 |
| `JWT_SECRET` | 一长串随机字符串 | Cookie 签名密钥，自己随便编个长的 |

保存后 **Deploy** 生效。

### 5. 导入初始频道数据

部署后先登录面板（访问 Worker 域名 `/`，输入密码）。

用下面的任一方式把 `worker-seed.json`（135 个初始频道）导入 KV：

**方式 A：面板里暂时没有"导入"按钮，用 curl：**
```bash
# 先登录后拿 Cookie（浏览器 F12 里复制 iptv_auth 的 cookie 值）
curl -X PUT https://YOUR-WORKER.workers.dev/api/channels \
  -H "Content-Type: application/json" \
  -H "Cookie: iptv_auth=你的cookie值" \
  --data-binary @worker-seed.json
```

**方式 B：在面板里一条条加**（少的话可行，135 条建议用方式 A）。

### 6. 电视盒子填订阅地址

TVBOX「配置地址」填：
```
https://YOUR-WORKER.workers.dev/subscription.json
```
或者直接填 m3u：
```
https://YOUR-WORKER.workers.dev/m3u
```

---

## 接口一览

| 路径 | 方法 | 鉴权 | 说明 |
|---|---|---|---|
| `/` `/admin` | GET | 否 | 管理面板页面（页面内操作需登录） |
| `/subscription.json` | GET | 否 | TVBOX 订阅 |
| `/m3u` | GET | 否 | m3u 播放列表 |
| `/api/login` | POST | 否 | 登录（body: `{"password":"..."}`） |
| `/api/logout` | GET | 否 | 登出 |
| `/api/channels` | GET | 是 | 列出全部频道 |
| `/api/channels` | PUT | 是 | 全量替换（导入种子数据用） |
| `/api/channel` | POST | 是 | 新增频道 |
| `/api/channel/:id` | PUT | 是 | 修改频道 |
| `/api/channel/:id` | DELETE | 是 | 删除频道 |
| `/api/probe` | POST | 是 | 批量测活（body: `{}` 或 `{"ids":[...]}`） |

## 注意事项

- **订阅权威源（S6 收敛）**：所有订阅入口统一指向单源 `https://raw.githubusercontent.com/songyouxi/IPTV-SOURCE/main/sources/channels.m3u`——含 CF Worker / Pages 的 `/subscription.json`、仓库根 `subscription.json`（GH Pages 静态发布）。Cloudflare KV 仅作为**管理面板数据源**（`/m3u` 与 `/api/channels` 的读写），与订阅权威源**用途分离**，二者不要求逐字节一致；`/m3u` 路由保留仅为面板兼容，订阅不再指向它。
- `ADMIN_PASSWORD` 和 `JWT_SECRET` 别用默认值，务必改成自己的。
- KV 有免费额度限制（每天 1000 次写、10 万次读），个人用足够。
- 批量测活默认测前 50 个，避免超出 Worker 的 subrequest 限制。
- 面板改数据后订阅**即时生效**（都读同一个 KV）。

## 文件

- `worker.js` — Worker 全部代码（含内嵌前端）
- `worker-seed.json` — 135 个初始频道（导入用）
