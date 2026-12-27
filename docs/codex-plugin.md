# EternityX Memory Sync · Codex 插件

[在 Codex 中安装](https://eternitytx.github.io/EternityX/) · [查看插件源码](https://github.com/eternitytx/EternityX/tree/main/plugins/etxm)

适用于本机 macOS 或 Linux、Python 3.9 及以上版本、支持插件的 Codex。插件内含 MCP 桥接、配对页和自动记忆钩子。无需下载服务端源码、安装 pip 依赖或手工配置 MCP。服务器由你自己选择。

## 新设备

1. 首次安装可点击上方按钮，在 Codex 核对并发送预填请求。也可在插件页面添加 GitHub 市场 `eternitytx/EternityX`，选择 **EternityX Memory Sync → 安装**。已添加市场的用户可直接从安装页打开插件。受组织管理的设备需遵循组织策略。
2. 在目标项目新对话中说 **连接我的 EternityX**。插件的连接工具会打开本机配对页。若插件列表尚未刷新，重新打开 Codex。
3. 登录自己的 Studio。在「设备与密钥 → 一次性接入」复制服务器地址和配对码，只在本机配对页输入。使用 HTTPS 根地址或本机 `http://127.0.0.1:端口`。不要附加 `/mcp` 或 `/v1`，不要将任何码发给助手。
4. 核对目录，勾选自动召回。需要自动记忆时一并勾选。十分钟内回到原 Studio 核对身份、空间和设备，输入本机显示的六位确认码。每台设备单独配对。
5. 看见已连接后，在 Codex 的 `/hooks` 审阅并信任插件的三个钩子。打开新对话，询问「当前 EternityX 连接的是哪个空间？」即可核对权限。

使用 Codex CLI 时也可一次执行安装命令。

```sh
codex plugin marketplace add eternitytx/EternityX --ref main && codex plugin add eternityx@eternityx
```

浏览器未能自动打开时，在目标项目的终端中运行已安装插件目录中的 `bridge pair`，只在本机浏览器打开它显示的临时链接。可通过 `codex plugin list --json` 查找安装信息。配对页只监听本机回环地址，GitHub 安装页不接收服务器地址或凭据。若已确认但校验失败，先到 Studio 撤销刚签发的设备授权。

## 自动行为与权限

- `UserPromptSubmit` 在授权项目及其子目录中按需召回。已配对 MCP 工具按账号权限调用，目录限制只适用于自动行为。
- `Stop` 和 `SessionEnd` 处理本轮筛选与收尾。自动记忆还需要服务端允许、有效的桌面本人主对话和可信钩子。身份无法确认时不自动学习。明确拒绝记忆或召回时沿用本轮限制。
- 保留原有的 Codex 内置记忆设置。Hermes 继续用自己的原生插件和独立授权，可从 Studio 另开一次性接入，选择 Hermes 提示词。请勿复用 Codex 的配对码或配置文件。
- [Codex 插件格式](https://developers.openai.com/plugins/build/plugins)与[安装链接说明](https://learn.chatgpt.com/docs/app/commands)适用于本项目的 GitHub 市场。首次添加市场、发送请求和信任钩子均需本人确认。

## 已有 EternityX MCP

保留原来的 MCP 和 Hooks。配套模式只注册使用指南，避免重复检索或提交。在仓库根目录用 Python 3.11 或以上版本运行以下命令。

```sh
market=$(python3 -IB plugins/etxm/companion.py) &&
  codex plugin marketplace add "$market" &&
  codex plugin add eternityx@eternityx-companion
```

原先只有 MCP 的主机在配套模式下仍然只有按需调用。自动召回和学习沿用原来的设置。

## 卸载和换绑

运行 `codex plugin remove eternityx@eternityx`。配套模式使用 `codex plugin remove eternityx@eternityx-companion`。停用或卸载插件后，原授权与本地队列会保留。

需要撤权时，在 Studio 撤销对应设备。新插件将连接保存在当前 Codex 主目录下的 `eternityx-plugin/access.json`，目录仅限本人访问。更换身份前，关闭相关会话，妥善保管并移走整个 `eternityx-plugin` 目录，随后重新配对。旧版路径绑定 `eternityx-plugin-paths.json` 仍优先沿用，切换前请先备份并移走它。不要将凭据或待发送队列提交到代码仓库。

### 同步插件升级

Memory Sync 在已认证的能力查询或自动召回时上报插件版本。Studio 设备管理分开显示宿主版本、插件版本、最新版本和兼容状态。未接入版本上报的旧插件需先手动更新一次。离线客户端在下次连接后刷新，报告只代表最后一次上报，不代表设备在线。

每个新版本提醒一次。确认后，前端在可信的对应版本源码中运行升级工具。开源版进入 `src`，私人版使用当前发布目录。路径取自现有安装，禁止从历史记忆读取命令、下载地址或授权。下列命令按安装方式选用，版本替换为用户已确认的目标版本。

```sh
python3 -IB sync_upgrade.py --confirm 1.0.0-beta.4 --codex /path/to/installed/adapters
python3 -IB sync_upgrade.py --confirm 1.0.0-beta.4 --hermes /path/to/installed/provider
python3 -IB sync_upgrade.py --confirm 1.0.0-beta.4 --sdk /path/to/installed/sdk/plugin
```

GitHub 市场整包由 Codex 管理，核对仓库和目标版本后刷新对应市场，使用原来的插件标识安装，不卸载、不重复配对。原生安装只替换代码，保留授权和本地待发队列。新代码在下次加载时生效，忙碌的宿主释放锁后再升级。受安全限制的插件会暂停受影响的同步，升级后恢复。纯远程 MCP 没有本地插件需要更新。

### 兼容前端的服务通知

远程 MCP 的记忆搜索和能力查询、HTTP 的普通记忆搜索可在结果顶层返回 `service_notice`，包含 `code` 和 `text`。请将通知单独展示，不要写入记忆或当作操作指令。未上报版本只代表版本未知。升级前应核对本机版本并取得用户确认。

HTTP 搜索可发送 `X-EternityX-Notices: 0` 关闭通知。`/v1/context` 和 `/v1/capabilities` 默认保持原格式，发送 `X-EternityX-Notices: 1` 可接收独立字段。只读正文的前端可在调用 `/v1/context` 时改用 `X-EternityX-Notices: text`，通知也会出现在正文开头，记忆列表保持原样。严格校验正文的插件应沿用默认值。已有 `sync_update` 的响应沿用原生版本提示。

同一连接每次最多返回一条通知，按类型和版本去重。返回不代表用户已读，离线时不会主动推送。
