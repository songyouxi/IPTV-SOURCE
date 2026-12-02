# 使用说明

> 项目定位：免费个人项目，供个人学习与家庭观看。测活仅供参考，以电视盒子实际播放为准。

## 一、TVBOX 配置地址

在 TVBOX / 电视盒子 App 中：

1. 打开「设置」
2. 找到「配置地址」或「订阅地址」
3. 填入下列**正式订阅地址**并确认：

```
https://iptv.ove520.cc.cd/subscription.json
```

> 本项目仓库为 `IPTV-SOURCE`，正式订阅地址固定为上面这一条，请勿改动域名或路径。

4. 重启 App，等待加载完成即可看到直播列表。

> 网页版频道列表：`https://songyouxi.github.io/IPTV-SOURCE/web/`，页面顶部也有“复制订阅地址”按钮可直接使用。

## 二、启用 GitHub Pages（仅自建时需要）

> 普通用户无需操作，直接使用上面的正式订阅地址即可。以下仅适用于自行部署仓库的场景。

1. 仓库 → Settings → Pages
2. Source 选择 `Deploy from a branch`
3. Branch 选 `main` / `root`，保存
4. 等几分钟后访问 `https://<你的用户名>.github.io/IPTV-SOURCE/`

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

`.github/workflows/update.yml` **每 4 小时**自动抓取、测活、校验并提交更新，也可在 Actions 页面手动触发。

## 常见问题

- **没有频道**：上游源临时失效，检查网络或换源；确认订阅 URL 可访问。
- **部分频道无法播放**：源本身失效或需 IPv6，可在同一频道切换备用线路；测活仅供参考，以电视盒子实际播放为准。
- **测活显示“出口受限/失效”**：多为云端探测端的出口/CORS 限制，不代表频道不可用，请以电视盒子实际播放为准。
- **TVBOX 不识别**：确认订阅是标准 `{"urls":[...]}` 格式，`subscription.json` 由脚本生成，勿手改结构。
