<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/eternityx-dark.svg">
  <img src="docs/eternityx.svg" alt="EternityX" width="100%">
</picture>

<p align="center"><a href="https://eternitytx.github.io/EternityX/"><img src="docs/install-codex.svg" width="208" alt="Install in Codex"></a></p>

<p align="center"><strong>EternityX Memory · 永恒记忆 · 1.0 Beta</strong></p>

**EternityX Memory** 是自托管的长期记忆系统，**EternityX Memory Sync** 负责 Codex 和 Hermes 接入。仓库和安装目录保留 `EternityX`，命令行运行 `./bin/etxm --help`。新 MCP 连接使用 `etxm` 和 `etxm_search` 等工具。[已有安装与兼容说明](docs/connectors.md#etxm)。

<p align="center"><strong>让 Codex、Hermes 和你的 AI 工具共用一份长期记忆。</strong></p>
<p align="center">
  <a href="README.en.md">English</a> ·
  <a href="docs/quickstart.md">快速开始</a> ·
  <a href="docs/connectors.md">接入客户端</a> ·
  <a href="docs/architecture.md">文档与架构</a> ·
  <a href="LICENSE">Apache 2.0</a>
</p>

你在 Codex 里定下周四验收，后来又改到周五。几天后，你在 Hermes 里开了个新会话。

> **你**　松林项目这周什么时候验收？
>
> **Hermes**　周五上午 10 点。周四留给外场测试，周五核对离线地图和偏航提醒。

**EternityX Memory（永恒记忆）** 是一套可自托管的长期记忆服务。两个客户端接入同一身份和项目后，都能查到最新决定。想知道时间是怎么改的？在 EternityX Memory 里点「版本」就能回看。

![EternityX Memory 示例。选中「每周验收时间」，右侧显示周五上午 10 点、记录来源和可见范围。](docs/eternityx-studio.png)

*上方为示例对话。截图来自 EternityX Memory，使用虚构的松林项目数据。*

## 先在本机跑起来

从 0.99 升级请先备份旧实例，按[迁移步骤转换副本并重新接入客户端](docs/operations.md#upgrade)。

[下载源码](https://github.com/eternitytx/EternityX/archive/refs/heads/main.zip)并解压，任选一种方式启动。首次运行会联网下载依赖和约 48 MB 的中文向量模型。**保存、检索和查看历史版本都不需要云端 API 密钥。**

**macOS**　安装 Apple 命令行工具后，双击 [Start EternityX.command](Start%20EternityX.command)。首次安装可能超过 20 分钟，完成后自动打开 EternityX Memory。使用期间保持终端窗口开启，按 `Control-C` 停止。

**Docker Compose**　在源码目录运行以下命令，打开终端打印的登录链接。链接两分钟内有效，只能使用一次。

```sh
sh scripts/docker.sh
```

默认仅通过本机 `127.0.0.1:19745` 访问。两种方式独立存储，默认端口相同。[更换端口、准备离线模型或停止容器](docs/quickstart.md)

### 首次使用 EternityX Memory

新建空间的首位用户登录后，可确认身份和空间、预览外观、连接 AI、设置记忆策略和配对 Agent，最后写入并检索第一条私人记忆。已有用户从「设置 → 账户与外观 → 使用引导」打开。刷新会回到上次保存的步骤。「稍后继续」保留进度，「跳过引导」结束本次引导，之后可从设置重新开始。仅保存步骤和状态，不保存未提交的表单。

本地检索无需 API 密钥。模型连接、预算、自动记忆和共享分别确认。跳过不会更改原有授权。请在 EternityX Memory 或客户端配对界面输入凭据，勿发到聊天中或放入命令参数。

macOS 本机服务启动后（Docker 用户从 EternityX Memory 设置进入），用 `./bin/etxm setup` 继续，或用 `./bin/etxm setup --step models` 直接配置模型。`./bin/etxm setup --json` 给 AI 和脚本输出静态操作说明，不读账号或记忆。已安装插件时，在目标项目内用 `etxm setup --agent codex` 或 `etxm setup --agent hermes` 启动交互配对。若命令不在 PATH 中，使用仓库内 `bin/etxm` 的绝对路径。已有连接无需重新配对。

可以先点「新增记忆」，把「每周验收时间」保存为周四，再编辑为周五。搜索「什么时候验收」，点开结果，比较当前内容和历史版本。

## 接入你常用的工具

1. [安装 Codex 插件](https://eternitytx.github.io/EternityX/)。首次从 GitHub 添加市场 `eternitytx/EternityX`。打开项目新对话，说「连接我的 EternityX」。
2. 在 EternityX Memory「设备与密钥 → 配对 Agent」复制服务器地址和一次性配对码。在本机配对页填写，核对项目目录，按需勾选自动记忆。请勿将配对码发到聊天中。
3. 10 分钟内回原 EternityX Memory 核对设备并输入六位确认码。在 Codex 的 `/hooks` 审阅并信任钩子，打开新对话使用。

[Hermes SDK 插件 · 开发预览](plugins/hermes/etxm/README.md)支持终端一次性配对、按项目自动召回和可选自动记忆。凭据由 Hermes 管理。需支持 Python SDK 的开发版和全新配置。稳定版 1.0.8 及已有用户请继续使用原生接入。

Hermes 请单独生成一次性接入，选择 Hermes 提示词。手动安装方式见服务根地址下的 `/connect.md`。

Codex 通过 Streamable HTTP 连接 `/mcp`，本地 Hook 需要本人核对并信任。Hermes 新设备使用独立配置，保留原生记忆插件，MCP 补充权限查询和草稿提议。已有自定义连接请先核对身份，避免重复安装。

在 EternityX Memory 的「设备与密钥」为每个客户端分别签发凭证。想在不同设备上接着做同一个项目，就选择相同的身份和项目。只需查阅时，使用只读凭证。

| 客户端 | 怎么用 |
| --- | --- |
| [Codex](docs/connectors.md#codex) | 配置并信任钩子，在提问时自动召回，授权后可在轮次结束时提炼新记忆。 |
| [Hermes](docs/connectors.md#hermes) | 通过原生 MemoryProvider 在回答前查找记忆，授权后同步本轮有长期价值的内容。 |
| [其他 MCP 客户端](docs/connectors.md#mcp) | 按需搜索、读取原文或提交私人草稿。自动触发取决于客户端。 |
| [自己的应用](docs/http.md) | 通过 HTTP API 集成。跨设备访问请先配置 [HTTPS](docs/https.md)。 |

[Codex 自包含插件](docs/codex-plugin.md)内置 MCP 和 Hooks，适用于 macOS、Linux 和 Python 3.9+。已有连接请保留原配置，避免重复安装。Hermes 继续使用独立授权。

EternityX Memory 在后台按项目和分支更新记忆关联。已准备好的图谱可随首次工作区读取一并返回，浏览器只缓存匿名布局坐标。首次建图或来源刚变更时需要等待更新。

## EternityX 会记住什么？

**提问时，先查本地。** 关键词和向量共同检索。普通自动召回最多带入 4 条相关记忆，已识别的冲突暂不注入。你可以随时说「这一轮不要记忆或召回」。

**在 EternityX Memory 问记忆。** [智能检索](docs/ask-routes.md#studio-单次语义核对)让局域网模型规划查询，分段阅读长记忆，按线索补查并引用原文。Codex 和 Hermes 的自动召回与日常审核可以独立授权。复杂审核仅在 Astra 授权有效时升级。

**对话后，按授权学习。** 开启[自动记忆](docs/automatic-learning.md)后，连接器会筛选偏好、纠正和项目决定，按策略生效或形成草稿。草稿不参与日常召回。在「学习记录」里可以核对来源、查看依据和撤销写入。

**项目多了，交给 Agent 整理。** [配置模型](docs/agent-config.md)并授权后，Astra 负责规划，Flash 负责执行。后台可以发现项目、归类经验、整理事实变化。单独开启[每日检索优化](docs/retrieval-optimization.md)后，系统可验证并调整本地排序和 Flash 补查策略，支持回退。

开启项目发现、每日全库读取和 Astra 终审后，Astra 每天分批研读当前私人空间的获准记忆，再跨批识别、命名和更新项目。没有本地线索的记忆也参与。Astra 会按共同交付目标推断父子项目。打开「项目」可展开子项目、查看归属依据和独立时间线。首页仅统计顶层项目，原档案和正式里程碑保持独立。

<details>
<summary>客户端验收、备份与开发接口</summary>

用[第三方 MCP 联验手册](docs/r10-b-harness.md)和临时合成资料，检查查询、读回、私人草稿、原连接撤权和重新连接后的只读权限。无需使用日常账号。

源码还提供四个本地接口，需由接入方显式调用。

- [增量来源](src/adapters/r11_chatgpt.py)从授权时的游标开始，每次只收一条已确认摘录。接入方须提供可信身份和连续序号。默认不连接 ChatGPT，不读取聊天历史。
- [加密增量备份](src/r11_backup.py)支持单次运行、重复运行核对和恢复点清单，写入前检查容量。使用已挂载的卷时需显式传入挂载点。定时执行和清理须另行配置。
- [导出影响检查](src/portable_impact.py)用原始摘要核对指定的 JSON 导出，统计记录副本及引用。检查范围仅限所选文件，不会删除记录。
- [清空私人记忆正文](src/body_clear.py)供本地开发者在本人确认后调用。清空选中记忆的当前和历史正文并移除索引，标题保留并归档。已有备份和导出不受影响。

</details>

## 数据由你保管

- macOS 全新安装的实例目录为 `~/Library/Application Support/EternityX`，Docker 数据卷挂载到 `/data`。数据库中的记忆正文可读，请保护实例和[备份](docs/operations.md)。
- [配置示例](.env.example)只放非敏感设置。云端整理和[自动深查](docs/adaptive-retrieval.md)会把获准的内容发送给所选模型。客户端也可能把召回片段带进自己的模型上下文。
- 在「设置 → 自动记忆」暂停学习，或在「设备与密钥」停用单个连接。暂停学习后仍能手动保存和搜索。

[记忆管家](docs/agent.md) · [图片检索](docs/images.md) · [参与开发](CONTRIBUTING.md) · [安全与隐私](SECURITY.md) · [第三方说明](THIRD_PARTY_NOTICES.md)

[服务端更新、备份与回滚](docs/server-updates.md)

[ChatGPT 网页版扩展 · 增量记忆](docs/chatgpt-web.md)
