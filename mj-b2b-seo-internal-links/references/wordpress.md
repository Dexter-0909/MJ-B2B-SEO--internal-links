# 对接 MJ-WP-builder 与站点原有 WordPress 编辑路径

从用户指定站点的 `AGENTS.md`、当前摘要或 `project.json` 获取目标站点、环境、源代码归属和已登记的 Router。沿当前项目与已有授权继续。项目没有登记 Router 时，优先核对本机的 `MJ-WP-builder`；站点已经有明确且获准的原生编辑路径时，沿该路径操作。仅做前台盘点时直接使用公开网址或已有快照。

通过 MJ 套件实施时，`MJ-WP-builder-content` 处理原生正文、已有 ACF 值和已存的关联设置，`MJ-WP-builder-design` 确认共享模板、查询和渲染规则，`MJ-WP-builder-delivery` 验证改后的来源页与目标页。只有环境或连接确实缺失且阻碍已授权任务时才查 `MJ-WP-builder-setup`。从其他兼容 Harness 发起时沿其现有分工继续。

| 前台链接出现的位置 | 谁负责 | 确认什么 |
| --- | --- | --- |
| 文章或普通页面正文 | Content | 目的站的文章类型、记录 ID、原始 post_content、编辑器及模板确实输出该正文 |
| 某产品、分类、能力页的 ACF 富文本 | Content | 实际记录、字段键和完整值，模板输出允许内联链接。嵌套集合要保留同级字段与顺序 |
| 相关产品关系、分类列表或原生菜单 | Content 或 Design | 现成关系或菜单记录由 Content 改值。自动查询和共用模板归 Design，先估算影响页面范围 |
| 共享模板、新增可编辑字段或模块 | Design | 确认代码归属、编辑界面、作用范围和发布方式，按受影响模板抽查 |
| 来源页和目标页的前台复核 | Delivery | 精确到段落、可见锚文本、实际 href 和目标响应，再接回原任务 |

## 建立本站的逐页编辑表

从项目绑定的 WordPress 环境导出公开对象、实际模板分配、分类关联、菜单位置和已注册的 ACF 字段类型。在已经定位到正确站点的 WP-CLI 环境运行以下命令。远程站可用该项目已有的 SSH 适配器把脚本通过标准输入传给 `wp eval-file -`，将 JSON 存回本站项目。[WP-CLI eval-file](https://developer.wordpress.org/cli/commands/eval-file/)

```bash
wp eval-file /path/to/mj-b2b-seo-internal-links/scripts/wp_owners.php > owners.json
python scripts/internal_links.py scan https://example.com/ --owners owners.json --out reviews/first
```

`owners.json` 保存对象 ID、分类关系、模板及字段结构。`page-map.md` 将这些记录与实测的进出链接关联。同一 URL 可以同时对应一个内容记录和一个 taxonomy term。归档应查实际查询与模板，区块主题、构建器数据和模板过滤器要查对应的最终渲染入口。注册的字段需要用实际模板和已保存的值再次确认。

Windows PowerShell 5 导出 JSON 时用 `wp eval-file <脚本路径> | Set-Content -Encoding UTF8 owners.json`，脚本可读取带 BOM 的 UTF-8 JSON。

| 经典 B2B Starter 中常见的模块 | 在当前站点核对 |
| --- | --- |
| 产品详情与相关型号 | 默认 Starter 可使用 `product_details_body` 保存富文本，`related_products` 保存选择的 ID。不同布局可能隐藏推荐或自动查询。分别查实际产品模板与查询。 |
| 分类指南与产品列表 | 默认 Starter 可由 `starter_category` 记录承载指南、图文模块，字段包括 `category_long_description` 与 `category_content_sections`。产品卡片查绑定的 `product_collection`、产品所属分类及子类查询。 |
| 行业方案与关联产品 | 默认模块可由 `industry_modules` 的行保存正文或链接，由 `industry_products` 保存选中的型号。核对当前模板如何取值。 |
| 首页、普通页面与文章 | 首页由实际首页 ID 和首页模板决定，各模块可来自本页字段、共享业务资料或模板。普通文章查 `the_content()` 的原生正文；底部「更多文章」常由另外的查询提供。 |

外观相近的定制站可能重新命名整套字段。以当前站点部署的主题、插件和真实记录校对上表，把「已匹配字段」「已核对模板输出」「已实际写入并复核」分别记在站点记录中。

## 一条建议如何落地

1. 在同一环境把前台原段落映射到原始记录和字段。已有的新旧资料、作用范围和生产授权沿用。写前保存原字段、对象 ID、当前版本和预期改动。可见 HTML 与存储字段可能经过自动分段、过滤或转义。字段经 esc_html 输出、短代码动态生成内容、第三方编辑器或只读关系时，按实际归属处理。
2. 对选中的 `existing-phrase`，导出**该字段原始值**到 UTF-8 文件。下面命令只生成改后副本并打印前后 SHA-256。它保留周围文字和换行，写入站内相对根路径。段落或锚文本不唯一、已存在目标链接、来源值或上下文变化时重新定位。全站抓取到的页面 HTML 不可充当原字段。

```bash
python scripts/internal_links.py prepare --audit results/before/audit.json --id CANDIDATE_ID --field field-before.html --out field-after.html
```

3. 比较差异，确认目标和锚文本。多条建议落在同一字段时对上一份已核对的改后副本继续准备，再统一写入。对需要加一句、跨标签或编辑器结构不受支持的情况，用原编辑器／保真的项目适配器完成同一范围的编辑。
   经典编辑器的富文本可以在标题后直接保存一行文字，前台渲染时才补出 `<p>`。脚本可在原字段开头、结尾或顶层标题和段落之间定位完整、唯一的普通段落，并保留标题、换行与原有排版。遇到短代码、动态区块、相同段落出现多次或原句跨越无法确认的边界时，回到原编辑器定位。
4. Content 选择项目实际支持的写入方式。MJ 套件可用 `node <HARNESS_ROOT>/MJ-WP-builder.mjs commands --json` 查看 Router 合同，再读 Content 当前适配器说明。对 REST 暴露的 ACF，使用 Content 文档指向的 REST helper 执行 `read-content → content-plan → content-apply`，带上目的站记录 ID、刚读取的版本和实际字段键。本地预览用项目已绑定的本地客户端，线上用现有适配器。富文本用可保留内联 HTML 的字段或原生编辑器保存。Harness 的 `blocks.text` 会转义 HTML。[WordPress REST 文章接口](https://developer.wordpress.org/rest-api/reference/posts/)
5. 每条记录串行更新，保留原操作回执。发现版本漂移应重新读取和计算。响应不明确时先读原 ID 和原任务记录。需要撤回时仅在现存值仍等于本次改后值时恢复原字段，已有并行编辑需合并。计划文件、数据库保存和前台显示分别核对。
   已有项目通过 WP-CLI 管理 ACF 时，按记录 ID 读取当前绑定的 field key、类型和未格式化值。使用该键在同一记录更新，保存后重新读取原字段。涉及分类内容页时，另核对它绑定的分类 ID、网格归属与同模板另一条记录。用户明确要求试改后撤回时，先验证原网址中的链接，再回读恢复后的原值和前台原句。[ACF 读取字段](https://www.advancedcustomfields.com/resources/get_field/) · [ACF 更新字段](https://www.advancedcustomfields.com/resources/update_field/)
6. 读取同一记录和字段，按使用的编辑器和字段形态做必要的后台保存重开检查。再从实际来源页核对原段落，点击或读取最终目标。下列命令重新发起公开 GET，要求来源段落及锚文本匹配、链接可跟随并直达目标、目标为可用 HTML。若来源为受保护的草稿或只经浏览器可见，则走获准的原生预览，对照同一组字段记录证据。

```bash
python scripts/internal_links.py verify --audit results/before/audit.json --id CANDIDATE_ID
```

最后按原范围重跑一次 scan，核对应入链、重复建议和相关断链。写明站点环境、已核对的记录和前台结果。索引、排名或询盘效果另看相应周期的数据。

`verify` 对应使用原句加链的 `existing-phrase` 候选。正文有改写、段落重复或链接靠浏览器渲染时，使用真实页面或授权预览核对经确认的新段落、可见锚文本和最终去向，连同字段回读保存证据。
