# MJ-B2B-SEO-Internal-Links

面向外贸 B2B 网站的 Codex Skill。盘点全站内链，在原文中找可核对的锚文本，比较历次扫描。WordPress 项目可以沿原编辑路径保存并复核。

## 安装

1. 登录有仓库访问权限的 GitHub 账号，下载 [v1.0.0 安装包](https://github.com/Dexter-0909/mj-b2b-seo-internal-links/releases/tag/v1.0.0)。
2. 解压，将完整的 `mj-b2b-seo-internal-links` 文件夹放进 Codex 用户技能目录，通常是 `~/.codex/skills/`。Windows 下通常是 `%USERPROFILE%\.codex\skills\`。已安装本版时可直接使用。
3. 在 Codex 输入 `$mj-b2b-seo-internal-links`。如当前会话尚未显示新 Skill，可在新会话中调用。

## 可直接复制给 Codex 的指令

### 首次盘点

```text
用 $mj-b2b-seo-internal-links 只读检查 https://example.com/，重点看产品详情页、分类页和采购指南。给出最值得补的 3 条正文内链，每条写明来源页、原句、锚文本、目标页和采购理由。把报告和基线存到当前网站项目。
```

### 给新文章补内链

```text
用 $mj-b2b-seo-internal-links 检查刚上线的 https://example.com/guides/new-article/。分别查旧页能从哪里链进来，以及这篇文章读者接下来需要看哪些已有产品、分类或工艺页。沿用已确认的主词和市场语言，先给建议。
```

### 对比上一轮

```text
用 $mj-b2b-seo-internal-links 复用本站同环境最近一次全站 audit.json。列出新增和失去的正文链接、尚待复查的旧页，以及值得处理的 1–3 条建议。保留本轮结果和上次基线。
```

### 实施已选中的 WordPress 内链

```text
用 $mj-b2b-seo-internal-links 在当前 WordPress 项目的指定环境实施候选 <候选编号>。沿现有编辑路径保存原值，修改对应记录的原字段。保存后回读字段，并在真实来源页核对原句、锚文本、实际 href 和目标响应。
```

实施前把示例网址、环境和候选编号替换成实际值。只提供公开网址时可以先完成只读盘点。

## 本地命令

需要 Python 3.11 或更新版本。以下命令从仓库根目录执行，每轮指定新的输出目录。历史对比使用同站、同环境的基线。

```sh
python mj-b2b-seo-internal-links/scripts/internal_links.py scan https://example.com/ --out reviews/round-01
python mj-b2b-seo-internal-links/scripts/internal_links.py scan https://example.com/ --focus /guides/new-article/ --previous reviews/round-01/audit.json --out reviews/round-02
python -B -m unittest discover -s mj-b2b-seo-internal-links/tests -v
```

- 安装后的入口见 [SKILL.md](mj-b2b-seo-internal-links/SKILL.md)。
- `--inventory`、`--targets` 和离线快照见[扫描手册](mj-b2b-seo-internal-links/references/scan.md)。
- 原字段副本 `prepare`、前台验收 `verify` 和 WordPress 编辑入口见[实施手册](mj-b2b-seo-internal-links/references/wordpress.md)。
- 原版功能、MJ 改动及测试范围见[评审记录](review.md)。

## 来源

MJ v1.0.0 基于老师提供的 `b2b-seo-internal-links v0.2.1`。原包及对应上游标签未见许可证，此仓库用于私有维护。 [上游 v0.2.1](https://github.com/jackzhang1314/b2b-seo-internal-links/tree/v0.2.1)
