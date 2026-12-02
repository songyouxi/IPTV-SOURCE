# Cloudflare 优选 IP 加速

电视盒子/手机走默认 CF 解析可能绕远路。本工具自动测速找出对你网络最快的 Cloudflare IP，生成各平台配置，加速 `iptv.ove520.cc.cd` 的访问。

## 原理

Cloudflare 的 IP 段（104.x / 172.x / 162.x）在全球任播，但**不同 IP 到你所在地的路由延迟差异很大**。工具并发测试一批 IP 的 TLS 握手 + 实际请求耗时，多次采样取中位数，找出最快的一批，让你把域名解析到这些 IP。

> 实测（本机）：默认解析 `162.159.130.234` 平均 ~0.47s，优选 IP 最快 ~0.30s，快约 30% 且更稳定。
> 结果因网络环境而异——**务必在电视盒子/路由器所在的网络环境运行工具**。

## 用法

```bash
# 默认测 iptv.ove520.cc.cd
python tools/cf_optimize.py

# 指定域名、采样次数、输出前N、并发
python tools/cf_optimize.py --domain iptv.ove520.cc.cd --samples 5 --top 5 --workers 20

# 自定义 IP 池（比如你已知的本地优选 IP）
python tools/cf_optimize.py --custom-ips 104.16.6.1,104.18.0.1,172.64.1.1

# 测其它 CF 域名
python tools/cf_optimize.py --domain 别的域名.com --path /
```

依赖：Python 3 + 系统 `curl`（Windows 用 curl.exe，一般系统自带）。无需第三方库。

## 输出文件（`output/`）

| 文件 | 用途 |
|---|---|
| `cf-ips.json` | 完整测速报告（每个IP的耗时/TLS/成败） |
| `hosts.txt` | 通用 hosts（多IP，供 DNS 轮询参考） |
| `hosts-windows.txt` | Windows hosts |
| `hosts-openwrt.txt` | OpenWrt / 路由器 hosts |
| `clash-dns.yaml` | Clash/OpenClash 的 `dns.hosts` 片段 |
| `verify.txt` | 带 `--resolve` 的验证命令 |

## 各平台落地方式

### 1. 电视盒子（能改 hosts）
把 `hosts.txt` 里最快的那行推到盒子的 `/etc/hosts`：
```
104.19.1.1 iptv.ove520.cc.cd
```
需 root。重启盒子网络或清除 DNS 缓存生效。

### 2. 路由器（OpenWrt / 梅林）【推荐，全屋生效】
- OpenWrt：把 `hosts-openwrt.txt` 内容加到 **网络 → DHCP/DNS → 其他主机记录**，或 `/etc/hosts`
- 梅林：Administrator System → hosts 文件
- 全屋设备（电视盒子、手机、电脑）都走优选 IP

### 3. Clash / OpenClash
把 `clash-dns.yaml` 的内容合并到 Clash 配置的 `dns.hosts` 下：
```yaml
dns:
  hosts:
    iptv.ove520.cc.cd: 104.19.1.1
```

### 4. 电脑临时验证
用 `verify.txt` 里的命令验证某个 IP 是否真的更快：
```bash
curl -I --resolve iptv.ove520.cc.cd:443:104.19.1.1 https://iptv.ove520.cc.cd/subscription.json
```

## 重要提醒

1. **别在 Cloudflare 后台改 A 记录**：CF 代理（橙云）模式下，后台 DNS 改成优选 IP 通常不生效——CF 会用边缘节点。优选 IP 必须在**客户端 hosts / DNS 层**做。
2. **多 IP 轮换**：`hosts.txt` 列了多个，但单个 hosts 一行一个域名最好只留最快的 1 个；想冗余可用支持轮询的 DNS 工具。
3. **IP 会变快变慢**：这是动态测速，建议定期（如每周）重跑一次更新 hosts。
4. **SNI 要保留**：优选 IP 配合域名使用（hosts 保留了域名，HTTPS 的 SNI 正常），证书不会报错。

## 定时自动更新（可选）

Linux/路由器可加 cron 每周重测并更新 hosts：
```cron
0 4 * * 0 cd /path/to/iptv-tvbox && python3 tools/cf_optimize.py --domain iptv.ove520.cc.cd --top 1
```
