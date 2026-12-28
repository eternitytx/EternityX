"use strict";
const el = id => document.getElementById(id);
const nonce = location.hash.slice(1);
history.replaceState(null, "", "/");
async function update(path = "/status", data = {}) {
  try {
    const res = await fetch(path, {method:"POST", cache:"no-store", credentials:"omit",
      headers:{"Content-Type":"application/json", "X-Pair":nonce}, body:JSON.stringify(data)});
    if (res.status === 400) {
      el("message").textContent = "请检查地址和配对码。请使用 HTTPS 或本机 127.0.0.1 地址。";
      el("submit").disabled = false;
      return;
    }
    if (!res.ok) throw Error();
    const s = await res.json();
    el("pair").hidden = s.state !== "ready";
    el("pin").textContent = s.pin || "";
    el("folder").textContent = s.folder;
    if (s.state === "ready") {
      el("message").textContent = "";
      return;
    }
    if (s.state === "done") {
      el("title").textContent = "已连接 " + s.project;
      el("message").textContent = s.user + " · 已核对 MCP 工具。请打开 Codex 新对话，在 /hooks 核对并信任插件钩子。" +
        (s.learning ? "自动记忆按授权运行。" : "本机自动记忆已关闭。");
      return;
    }
    if (s.state === "failed") {
      el("title").textContent = "未完成配对";
      el("message").textContent = (s.issued ? "已签发授权，连接校验或本机保存失败。请在 EternityX Memory 撤销刚才的设备授权。" :
        "请检查服务器地址、网络和配对码有效期。") + "请重新生成配对码，稍后从 Codex 重新连接。";
      return;
    }
    el("title").textContent = s.pin ? "在原 EternityX Memory 输入确认码" : "正在连接";
    el("message").textContent = s.pin ? "请先核对账号、空间和新设备。确认后本页会自动更新。" :
      s.state === "checking" ? "正在核对记忆工具…" : "正在等待服务器响应…";
    setTimeout(() => update(), 1200);
  } catch {
    el("pin").textContent = "";
    el("pair").hidden = true;
    el("message").textContent = "本机配对页已关闭或失效。请在 Codex 重新发起连接。";
  }
}
el("pair").onsubmit = e => {
  e.preventDefault();
  el("submit").disabled = true;
  update("/start", {url:el("url").value, code:el("code").value,
                    confirm:el("confirm").checked, learning:el("learn").checked});
  el("code").value = "";
};
update();
