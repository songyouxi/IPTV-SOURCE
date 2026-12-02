# 使用说明

## 一、TVBOX 配置地址

在 TVBOX / 电视盒子 App 中：

1. 打开「设置」
2. 找到「配置地址」或「订阅地址」
3. 填入下列任一地址并确认：

```
# GitHub Pages（推荐，稳定）
https://songyouxi.github.io/IPTV-SOURCE/subscription.json

# GitHub Raw
https://raw.githubusercontent.com/songyouxi/IPTV-SOURCE/main/subscription.json
```

4. 重启 App，等待加载完成即可看到直播列表。

> 把 `songyouxi` 替换成你的 GitHub 用户名。

## 二、启用 GitHub Pages

1. 仓库 → Settings → Pages
2. Source 选择 `Deploy from a branch`
3. Branch 选 `main` / `root`，保存
4. 等几分钟后访问 `https://songyouxi.github.io/IPTV-SOURCE/`

## 三、本地更新源

```bash
# 安装依赖
pip install -r requirements.txt

# 抓取上游 + 去重 + 生成订阅
python scripts/update.py --output subscription.json

# 校验可用性（会真实发包，耗时较长）
python scripts/validate.py sources/channels.m3u --out sources/ok.m3u
```

## 四、自定义源

编辑 `configs/sources.json`，按格式添加：

```json
{
  "name": "我的源",
  "url": "https://example.com/my.m3u",
  "enabled": true,
  "note": "备注"
}
```

也可直接编辑 `sources/channels.m3u` 手动增删频道。

## 五、添加 EPG

把真实 EPG 的 XML 放到 `sources/epg.xml`，或在 `configs/tvbox.json` 的 `epg` 字段填在线地址。

## 六、自动化

`.github/workflows/update.yml` 每天 UTC 01:00 自动抓取、校验并提交更新，也可在 Actions 页面手动触发。

## 常见问题

- **没有频道**：上游源临时失效，检查网络或换源；确认订阅 URL 可访问。
- **部分频道无法播放**：源本身失效或需 IPv6，运行 `validate.py` 过滤。
- **TVBOX 不识别**：确认订阅是标准 `{"urls":[...]}` 格式，`subscription.json` 由脚本生成，勿手改结构。
