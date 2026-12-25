# Hermes 记忆诊断（MemoryProvider）

在已授权的交互会话中调用 `eternityx_diagnose`，无需参数。它只主动读取当前连接的 capabilities 和本地待提交任务数，不重放原问题。`api_version` 是接口版本，不是服务发布版本；`profile_pending_jobs` 按当前配置统计，未知为 null，零不代表已入库。

`current` 和 `previous` 为最近完成的两次预取。诊断提问本身也可能触发预取。`elapsed_ms` 仅计插件调用，`returned` 为可计数的响应条数，`prepared` 与 `chars` 为准备交给 Hermes 的记忆条数和字符数，不能证明模型收到或采纳。`empty` 表示服务返回空结果，`filtered` 表示未通过本地筛选，`skipped` 表示未取得可计量响应，另有 `error` 和 `timeout`。在进入预取前被拒绝或失效的会话不会产生事件。

调用 `eternityx_feedback` 时提供 `event` 和 `reason`。标签为 `irrelevant`、`wrong_project`、`stale`、`conflict`、`sensitive`、`missed`、`useful`。每次预取保留一个标签，重复标记覆盖，不累计投票。没有准备任何结果时仅允许对空结果或过滤结果标记 `missed`。

诊断历史只保留当前进程本会话最近 32 个事件，不保留消息、记忆正文或凭据。事件标识随机生成。反馈不写入服务端，不改变排序或删除记忆。切换会话、结束或暂停时清空。诊断结果作为工具响应可能随聊天记录保留。
