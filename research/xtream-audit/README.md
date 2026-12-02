# Xtream Codes 面板鉴权分析工具包

> **用途**：在自有/已授权的测试环境里，分析付费 IPTV 面板的鉴权机制与接口暴露面。
> 所有目标参数通过命令行或占位符注入，不硬编码任何真实第三方信息。

## 模块

| 文件 | 作用 |
|---|---|
| `probe.py` | 接口探测：账号信息、到期时间、频道列表、导出 m3u |
| `brute_enum.py` | 越权/枚举：未授权接口、弱口令、账号枚举、stream_id IDOR |
| `sign_audit.py` | 签名型 URL 分析：识别 token/exp/auth_key 规律，生成重放/延期候选 |
| `README.md` | 本说明 + 判读指南 |

## 快速用法

```bash
# 1) 看账号信息与到期时间
python probe.py --base http://HOST:PORT --user USER --pass PASS --info

# 2) 拉频道列表并导出 m3u
python probe.py --base http://HOST:PORT --user USER --pass PASS --streams --out channels.m3u

# 3) 未授权接口 + 弱口令 + IDOR 全量测试
python brute_enum.py --base http://HOST:PORT --mode all

# 4) 指定字典爆破
python brute_enum.py --base http://HOST:PORT --mode weak --users users.txt --pwlist pass.txt

# 5) 签名 URL 分析（samples.txt 每行一条同频道不同时间的 URL）
python sign_audit.py --samples samples.txt
```

## 判读指南

### probe.py 输出怎么看
- `active: 1` + 有 `exp_date` → 账号有效，能看到到期时间
- `max_connections` → 并发上限，超过会顶号
- `allowed_ips` → 若有值，说明绑定 IP，需要在对应出口测

### brute_enum.py 判读
- **未授权接口**返回 200 且含 `user_info` → 面板鉴权形同虚设
- **弱口令命中** `[HIT]` → 直接用该账号走 probe 导出
- **IDOR**：stream_id 连续可访问说明频道未做归属校验
- `LEAK:sql/path` → 有信息泄露，可进一步利用

### sign_audit.py 判读
- `exp` 识别为 Unix 时间戳 → 尝试直接改大（脚本已生成候选）
- `token` 识别为 MD5/SHA1 → 收集多组样本推算法，或找客户端里的硬编码 secret
- `JWT` → 解 payload 看是否改 `exp`/`user` 后能重签（需密钥）或存在 alg:none 漏洞

## 下一步（按目标形态）

| 目标形态 | 推荐路线 |
|---|---|
| Xtream 面板 + 弱鉴权 | probe → brute_enum → 导出 m3u |
| Xtream 面板 + 签名 URL | probe → sign_audit → 推签名算法 |
| 有客户端 App | jadx 搜 `api_key/secret/token/sign/license`，Frida hook `isVip()/getStreamUrl()` |
| AES-128 加密 m3u8 | 从 `#EXT-X-KEY URI` 取密钥，ffmpeg 解密 |
| DRM（SAMPLE-AES + Widevine） | 需 CDM/密钥提取，难度最高 |

## 边界

仅用于**自有或已书面授权**的测试目标。对任何非授权系统使用这些脚本造成的后果由使用者自行承担。
