# IPTV 播放源 · TVBOX 订阅项目

一个开箱即用的 TVBOX / 电视盒子播放源订阅方案：聚合公开 IPTV 直播源、自动去重校验、生成 TVBOX 兼容的订阅 JSON，并通过 GitHub Actions 每天定时更新。

## 特性

- ✅ **TVBOX 原生兼容**：输出标准 `urls` 订阅格式，直接粘贴到 TVBOX「配置地址」即可用
- ✅ **多线路聚合**：内置多个公开源，自动合并、按频道名去重、优先保留高可用线路
- ✅ **自动校验**：定时探测源可用性，剔除失效线路
- ✅ **EPG 支持**：附带电子节目单接口
- ✅ **零依赖部署**：Python 标准库即可运行，GitHub Pages 直接做订阅托管
- ✅ **每日自动更新**：GitHub Actions 定时抓取、校验、提交

## 网页版频道列表

在线浏览、搜索、按分组筛选、在线测活、直接播放预览：

```
https://songyouxi.github.io/IPTV-SOURCE/web/
```

## 快速使用

### 方式一：直接用在线订阅（推荐）

在 TVBOX 的「设置 → 配置地址」中填入：

```
https://<你的用户名>.github.io/iptv-tvbox/subscription.json
```

或 GitHub Raw：

```
https://raw.githubusercontent.com/<你的用户名>/iptv-tvbox/main/subscription.json
```

### 方式二：本地生成

```bash
pip install -r requirements.txt
python scripts/update.py --output subscription.json
```

## 目录结构

```
.
├── subscription.json        # 生成好的 TVBOX 订阅（主产物）
├── configs/
│   ├── sources.json         # 上游源地址清单
│   └── tvbox.json           # TVBOX 完整配置模板（含点播/爬虫）
├── sources/
│   ├── channels.txt         # 聚合后的 m3u 源（可读）
│   └── epg.xml              # 电子节目单（可选）
├── scripts/
│   ├── update.py            # 聚合 + 去重 + 生成订阅
│   ├── validate.py          # 源可用性探测
│   └── utils.py             # 公共工具函数
├── .github/workflows/
│   └── update.yml           # 每日定时更新
└── docs/
    └── usage.md             # 详细使用说明
```

## 免责声明

本项目仅收录公开可访问的直播源地址，供个人学习与家庭观看使用。请遵守当地法律法规，勿用于商业用途。源地址版权归原版权方所有。

## License

MIT
