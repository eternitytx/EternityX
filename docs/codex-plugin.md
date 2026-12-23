# EternityX Codex 插件

在 macOS 或 Linux 的 Codex 本地主机上使用。插件遵循 [Codex 插件格式](https://developers.openai.com/plugins/build/plugins)，由项目仓库分发。Codex 的内置记忆开关独立管理。两个安装方式只选一种。

## 已有 EternityX MCP

保留原来的 MCP 和 Hooks。配套模式只注册使用指南，避免重复检索或提交。在仓库根目录用 Python 3.11 或以上版本运行以下命令。

```sh
market=$(python3 -IB plugins/eternityx/companion.py) &&
  codex plugin marketplace add "$market" &&
  codex plugin add eternityx@eternityx-companion
```

原先只有 MCP 的主机在配套模式下仍然只有按需调用。自动召回和学习沿用原来的设置。

## 新的 Codex 主机

先在 Studio 为 Codex 单独配对。使用本人已有的客户端 JSON 配置，保留其文件位置、授权目录和隐私设置。不要使用其他客户端的配置、设备接入码或浏览器会话。请将配置文件留在仓库外，权限设为 0600。

在安装好 EternityX 依赖的 Python 3.11 环境中，从可信的源码根目录执行以下命令。将示例路径换成本机的 Codex 配置路径。插件运行时会使用该源码目录及解释器，请保留它们。

```sh
python -IB plugins/eternityx/connect.py bind --profile "$HOME/.config/eternityx-clients/eternityx.json" &&
  codex plugin marketplace add "$PWD" &&
  codex plugin add eternityx@eternityx
```

打开新的 Codex 会话，按客户端提示审阅插件 Hooks 的路径和内容。通过 `codex plugin list --json` 查看启用状态，调用 `eternityx_capabilities` 核对项目、身份和权限。首次安装只绑定配置文件、解释器及代码路径，不复制密钥，不授予学习权限。

插件通过 stdio 复用现有 MCP 适配器。UserPromptSubmit 用于提问前召回，Stop 和 SessionEnd 沿用既有的学习授权及收尾规则。未授权目录、身份不符或未获信任的 Hooks 不提供自动学习。Hermes 继续使用自己的原生连接器和 MCP。

## 卸载

运行 `codex plugin remove eternityx@eternityx`，配套模式使用 `codex plugin remove eternityx@eternityx-companion`。完整模式的路径绑定在 Codex 主目录的 `eternityx-plugin-paths.json`。需要更换配置时，先卸载，将该路径文件移走，再重新绑定。保留原始客户端配置和队列。停用插件不会撤销已签发的设备授权，撤权请在 Studio 操作。
