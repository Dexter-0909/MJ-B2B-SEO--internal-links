# 盘点与命令

脚本使用 Python 3.11 或更高版本的标准库。从本 Skill 目录执行，或把脚本名换成绝对路径。报告写到客户项目的独立结果目录。每次扫描用新目录，以便比较实施前后。

## 从网站开始

```bash
python scripts/internal_links.py scan https://example.com/ --out results/before
python scripts/internal_links.py scan https://example.com/ --focus /capabilities/five-axis/ --targets targets.json --inventory published-urls.txt --limit 200 --out results/focused
```

第一个命令只需首页。其余参数都可选。起始地址使用最终首页，使用子目录首页时只检查该目录。同域同协议，默认检查 100 个地址。工具会尝试 robots.txt 声明的 Sitemap 或 WordPress 常见入口，兼容 Sitemap 索引和 gzip。HTTP 探测只读取公开 HTML，不执行页面脚本。动态渲染、受登录保护或本地预览禁止爬虫时，从获准的浏览器打开实际页面，提供渲染快照。不要为了盘点修改站点索引设置。

`published-urls.txt` 每行一个已知地址，可从已发布的 CMS 内容或人工清单取得。利用 Sitemap、搜索数据和 CMS 名单补全待检查页面，入链数量取自实际页面链接。`--focus` 可重复，只限制建议的来源或目标。它仍会读取同站其他页面，以便发现哪些旧页适合指过来。

`targets.json` 可引入业务重点和已经核实的别称。默认也会尝试其他页面的 H1（缺失时回退到页面标题）。别称使用目标页面实际能承接的说法，保留大小写、单复数或本地语言的自然形式。

```json
[
  {
    "url": "/capabilities/five-axis/",
    "anchors": ["five-axis machining", "5-axis CNC machining"],
    "priority": true
  }
]
```

## 从渲染快照开始

为项目内已有的 UTF-8 HTML 建立以下清单。状态码、最终落地地址、HTTP 层 robots 与 canonical 来自实际响应。记录跳转时，把原地址和最终地址列成两条。路径相对于清单目录。只提供当前已授权站点的相关公开内容或必要的预览正文，避免保存登录凭据。

```json
{
  "site": "https://example.com/",
  "captured_at": "2026-11-01T10:12:00+08:00",
  "pages": [
    {"url": "/", "status": 200, "html_file": "home.html"},
    {"url": "/capabilities/five-axis/", "status": 200, "html_file": "capability.html", "x_robots_tag": "noindex"},
    {"url": "/former-capability/", "status": 301, "redirect": "/capabilities/five-axis/"}
  ]
}
```

```bash
python scripts/internal_links.py scan https://example.com/ --snapshots capture.json --out results/offline
```

`captured_at` 可记录获取快照的带时区时间。缺失时采集时间留空，另记本次分析时间。`http_canonicals` 可传 HTTP Link 响应头声明的规范地址数组。实际 noindex 测试环境可加 `--preview`，这样仍能分析预览站点的页面关系。该模式单列页面级 noindex/nofollow，保留链接自身的 nofollow 排除，并标注验收环境。线上有意隐藏的页面仍需按业务用途排除。

## 看懂结果

首次看 `report.md` 和 `page-map.md`（提供 `--owners` 时生成）。下次复查看 `cycle.md`。完整 `audit.json` 保存页面状态、深度、不同入链来源数、每条链接的位置与文字、已发现未读的地址、现有链接问题、锚文本冲突及候选编号。首页报告最多展示三处现有措辞、三处仅有词面重合的线索。指定重点页时也列出现有链接及其位置。JSON 保留全部明细。

- `existing-phrase` 来自本页唯一段落中的单个可定位措辞。核对原字段后，可生成改后副本。`editorial-review` 包含词汇重合、重复段落或重复锚文本，需回到正文判断是否适合编辑。没有候选的重点页仍应检查使用场景、工艺俗称、分类入口与新页面的反向引用。纯语义、跨标签和中文近义表述需补查。
- 抓取限额、robots、缺少 JS 渲染或 CMS 清单都会影响结论。零入链写成「本次样本未发现入链」。菜单、卡片和段落的归类取决于实际 HTML 语义与可识别标记。未识别的区域按 other 记录，可在浏览器核实。
- 同页锚点、自链、外站、后台、下载、搜索和复杂筛选参数不参与候选。保留 WordPress 原生数字页面链接，带常见追踪参数的链接另行标记。重定向、异常响应、另有 canonical、正式环境的 noindex 目标不用于新链接。跨域或跨市场需另行核实。
- 产品配置、筛选、带型号的询价入口在 `parameter_links` 中单列来源、位置、目标路径及参数名。参数值不写入此清单。分析页面间关系时将这类操作与普通正文链接分开计算。
- 诊断主要导航与产品分类时，结合分类是否能逐层走到产品、正文是否确有下一步。分层目录的设计依据可参考 Google 的导航说明。[Google 网站导航结构](https://developers.google.com/search/docs/specialty/ecommerce/help-google-understand-your-ecommerce-site-structure)
