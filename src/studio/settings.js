"use strict";

// Settings pages share navigation only. Replace the whole editor on
// every route change so a previous page or identity cannot finish into it.
window.eternityxSettings = (() => {
  const titles = {
    settings:"自动记忆",
    clients:"设备与密钥", privacy:"隐私与例外", account:"账户与外观",
  };
  const icons = {settings:"Inbox",
    clients:"KeyRound",privacy:"ShieldCheck",account:"Users"};
  const panels = { plans: "settingsPlans", limits: "settingsLimits", retrieval: "settingsRetrieval",
    daily: "settingsDaily", sota:"settingsSota", advanced: "settingsAdvanced", writing: "settingsWriting", maintenance: "settingsMaintenance" };
  const panel = key => Object.hasOwn(panels, key) ? panels[key] : "";
  const destination = key => panel(key) ? "settings" : key === "private" ? "privacy" : key;
  const category = key => Object.hasOwn(titles, destination(key)) ? titles[destination(key)] : "";

  function row(id, title, value, body) {
    return `<section class="settings-row" id="${id}">
      <header><h2>${esc(title)}</h2><small class="settings-value">${esc(value)}</small></header>
      <div class="settings-editor">${body}</div>
    </section>`;
  }

  function mount(host, key, body) {
    const selected = destination(key);
    let shell = host.querySelector(".ws-settings");
    if (!shell) {
      host.innerHTML = `<div class="ws-content ws-settings">
        <div class="ws-title"><h2>设置</h2><span></span></div>
        <nav id="settingsNav" aria-label="设置分类">
          ${Object.entries(titles).map(([route, title]) => action(title, "route " + route, icons[route])).join("")}
        </nav>
        <div id="settingsBody"></div>
        <p class="err" role="alert"></p>
      </div>`;
      shell = host.firstElementChild;
    }
    const identity = shell.querySelector(".ws-title span");
    identity.textContent = selected === "account" ? "" : `账号 ${store.user} · 空间 ${store.project}`;
    for (const button of shell.querySelectorAll("#settingsNav button")) {
      if (button.dataset.cmd === "route " + selected) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
    const nav=shell.querySelector("#settingsNav");
    nav.onkeydown=event=>{
      const buttons=[...nav.querySelectorAll("button")], i=buttons.indexOf(event.target);
      const pos={ArrowDown:i+1,ArrowUp:i-1,ArrowRight:i+1,ArrowLeft:i-1,Home:0,End:buttons.length-1}[event.key];
      if (i<0 || !Number.isInteger(pos)) return;
      event.preventDefault();
      buttons[(pos+buttons.length)%buttons.length].focus();
    };
    shell.querySelector(".err").textContent = "";
    shell.querySelector("#settingsBody").innerHTML = body;
  }

  function current(root) {
    const { user, project } = store, session = token;
    return () => root.isConnected && session === token && store?.user === user && store?.project === project;
  }

  function chatgptPanel(root, live) {
    const panel = root.querySelector("#chatgpt-link"), box = panel.querySelector(".chat-pair");
    const find = selector => box.querySelector(selector);
    const names = {capture:"同步码", recall:"召回码"};
    const scope = `${store.user} · ${store.project}`;
    const active = () => live() && panel.open;
    const pins = new Map();
    let generation = 0, busy = false, poll, visible = false, linked = false, lastCheck = 0;
    const button = (label, op) => `<button type="button" class="action" data-chat="${op}">${label}</button>`;
    function card(kind, title, intro, steps, address) {
      const capture = kind === "capture";
      return `<section class="chat-method" data-purpose="${kind}">
        <div class="chat-line"><h3>${title}</h3><span class="chat-count"></span></div>
        <p>${intro}</p><small class="chat-progress"></small>
        <details class="chat-instructions">
          <summary>${kind === "capture" ? "安装与配对" : "连接 ChatGPT"}</summary>
          <ol>${steps.map(step => `<li>${step}</li>`).join("")}</ol>
        </details>
        ${capture ? '<label class="web-review" hidden><input type="checkbox"><span></span></label>' :
          `<div class="chat-address"><code>${esc(address)}</code></div>`}
        <div class="chat-line chat-actions">${capture ? button("生成配对信息",kind) :
          button("复制 MCP 地址","copy") + button("备用召回码",kind)}</div>
        <small role="status"></small>
        <div class="chat-pin"></div>
        <div class="chat-line"><button type="button" hidden class="action" data-chat="disconnect">撤销${capture ? "网页同步" : "只读召回"}</button></div>
      </section>`;
    }
    let server = "", selection = "";
    function render(origin) {
      server = origin;
      const download = `<a href="${esc(origin)}/chatgpt/extension.zip" download>下载 Chrome 扩展</a>`;
      find(".chat-methods").innerHTML =
        card("capture","网页增量同步","扩展只提交本对话新发的偏好、决定等短句，进入私人审核。刷新或换对话后停止。", [
          `先开启自动记忆。${download}，解压后在开发者模式下加载。`,
          "生成并复制配对信息。切到已有消息的 ChatGPT 个人对话，再打开扩展粘贴。首页不能开启。",
          "授权最长 7 天。跳过历史和 AI 回复。请勿用于共享账号、群聊或临时聊天。"
        ],origin) +
        card("recall","按需召回 · MCP","ChatGPT 可按主题只读检索你的私人记忆，每次最多向 OpenAI 提供 3 条片段。", [
          "在 ChatGPT 添加自定义 MCP 服务器，填写 MCP 地址，选择 OAuth。",
          "在授权页核对已登录的 Studio 账号和空间，确认只读连接。未登录时可用召回码。",
          "授权最长 30 天，由 ChatGPT 决定何时调用。"
        ],origin + "/chatgpt/mcp");

    }
    const method = kind => find(`[data-purpose="${kind}"]`);
    function clearPin(kind, message = "") {
      clearTimeout(pins.get(kind)?.timer);
      pins.delete(kind);
      method(kind).querySelector(".chat-pin").replaceChildren();
      method(kind).querySelector('[role="status"]').textContent = message;
      find(`[data-chat="${kind}"]`).hidden = false;
      if (kind === "capture") {
        find(".web-review").hidden = !selection;
        find(".web-review input").checked = false;
      }
    }
    function showPin(kind, pin, count, deadline) {
      const container = method(kind).querySelector(".chat-pin");
      find(`[data-chat="${kind}"]`).hidden = true;
      const until = new Date(deadline).toLocaleTimeString("zh-CN",{hour12:false});
      method(kind).querySelector('[role="status"]').textContent = `一次性${names[kind]} · ${until} 前使用`;
      const capture = kind === "capture";
      container.innerHTML = `${capture ? '<small>含服务器地址和同步码。在目标对话的扩展中粘贴一次即可。</small><details><summary>手动填写</summary><code></code></details>' : '<code></code>'}
        <div class="chat-line">${capture ? button("复制配对信息","bundle") : button("复制召回码","copy")}${button("收起并清除","hide")}</div>
        <small>5 分钟有效。请勿发到对话中。收起只清除本页显示，未使用的码到期前仍可使用。</small>`;
      container.querySelector("code").textContent = capture ? server + "\n" + pin : pin;
      const timer = setTimeout(() => {
        clearPin(kind,"配对码已过期，请重新生成。");
        schedule();
      }, deadline - Date.now());
      pins.set(kind,{count,deadline,timer});
    }
    function schedule() {
      clearTimeout(poll);
      if (!active() || !visible || document.hidden || busy || (!linked && !pins.size)) return;
      poll = setTimeout(() => {
        if (active() && visible && !document.hidden) send("status",undefined,true);
      }, pins.size ? 6000 : 60000);
    }
    function reset() {
      ++generation;
      busy = linked = false;
      lastCheck = 0;
      clearTimeout(poll);
      for (const kind of pins.keys()) clearPin(kind);
      find(".chat-methods").replaceChildren();
      find('[data-chat="revoke"]').hidden = true;
      find('[data-chat="status"]').disabled = false;
      find(".chat-state").textContent = "";
    }
    async function send(op = "status", purpose, quiet = false, review = "") {
      if (!active() || busy) return;
      const request = generation, start = Date.now();
      const current = () => active() && generation === request;
      const state = find(".chat-state");
      busy = true;
      clearTimeout(poll);
      const controls = box.querySelectorAll('button[data-chat]:not([data-chat="copy"],[data-chat="hide"])');
      controls.forEach(b => b.disabled = true);
      if (!quiet) state.textContent = op === "grant" ? "正在生成…" : op === "revoke" ? "正在撤销…" : "正在核对授权…";
      try {
        const data = await api("studio/chatgpt",{op,purpose,consent:op==="grant",confirm:op==="revoke",...(review ? {review} : {})},"POST",current);
        if (!current()) return;
        if (!data.enabled) {
          reset();
          state.textContent = "请先配置 Studio HTTPS 访问，再刷新授权。";
          return;
        }
        if (!method("capture") || server !== data.origin) {
          for (const kind of pins.keys()) clearPin(kind);
          render(data.origin);
          selection = "";
        }
        const opt = find(".web-review");
        if (selection !== (data.review?.selection || "")) opt.querySelector("input").checked = false;
        selection = data.review?.selection || "";
        opt.hidden = !selection || pins.has("capture") || !!(purpose === "capture" && data.pin);
        opt.querySelector("span").textContent = selection ?
          `允许 ${data.review.model} 审核本次连接的新短句并自动保存通过的私人记忆${data.review.plain ? "（局域网明文传输）" : ""}。不向云端转交。` : "";
        const waiting = data.oauth_stage === "redirect";
        linked = data.links.length > 0 || waiting;
        find('[data-chat="revoke"]').hidden = !["capture","recall"].every(k => data.links.some(l => l.purpose === k));
        lastCheck = Date.now();
        for (const kind of Object.keys(names)) {
          const links = data.links.filter(x => x.purpose === kind), count = links.length;
          const group = method(kind);
          group.querySelector('[data-chat="disconnect"]').hidden = !count && !pins.has(kind) && !(purpose === kind && data.pin);
          group.querySelector(".chat-count").textContent = count ? `${count} 个未到期授权` : "暂无授权";
          const expires = Math.min(...links.map(x => x.expires)) * 1000;
          const until = count && Number.isFinite(expires) ? `${count > 1 ? "最早" : ""}${new Date(expires).toLocaleString("zh-CN",{hour12:false})} 到期。` : "";
          group.querySelector(".chat-progress").textContent = !count ? "" : until + (kind === "capture"
            ? `已核对 ${links.reduce((n,x) => n+x.cursor,0)} 条候选。是否开启以扩展 ON 为准。`
            : `只读调用 ${links.reduce((n,x) => n+x.cursor,0)} 次。不会开启网页同步。`);
          if (kind === "recall" && !count && data.oauth_stage) {
            group.querySelector(".chat-progress").textContent = waiting ? "已同意，等待 ChatGPT 换取只读授权。" :
              data.oauth_stage === "expired" ? "授权码已到期，未完成交换。请检查 ChatGPT 能否访问此服务器。" :
              "尚未完成授权，请从 ChatGPT 的插件详情重新关联。";
          }
          const pending = pins.get(kind);
          if (op === "revoke" && (!purpose || purpose === kind)) clearPin(kind);
          else if (pending && count > pending.count) clearPin(kind,"已检测到新增授权，配对码已收起。");
          if (purpose === kind && data.pin) showPin(kind,data.pin,count,start+300000);
        }
        state.textContent = op === "revoke" ? (purpose ? "已撤销所选用途的授权和未使用的码。" : "已撤销两项连接和未使用的配对码。") :
          `上次核对 ${new Date(lastCheck).toLocaleTimeString("zh-CN",{hour12:false})}`;
      } catch {
        if (!current()) return;
        if (op === "status" || op === "revoke") reset();
        const feedback = op === "grant" && purpose && method(purpose)?.querySelector('[role="status"]');
        if (feedback) state.textContent = "";
        (feedback || state).textContent = op === "revoke" ? "无法确认撤销结果，请刷新授权。" : purpose === "capture" ? "未能生成同步码。请检查自动记忆是否已开启且未暂停。" :
          purpose === "recall" ? "未能生成召回码。请检查私人空间权限和网络后重试。" :
          "无法核对授权，请确认私人空间权限和网络后刷新。";
      } finally {
        if (current()) {
          busy = false;
          controls.forEach(b => b.disabled = false);
          schedule();
        }
      }
    }
    box.onclick = async e => {
      const target = e.target.closest("button[data-chat]"), op = target?.dataset.chat;
      if (!active() || !op || target.disabled) return;
      const group = target.closest("[data-purpose]"), kind = group?.dataset.purpose;
      if (op === "hide") {
        clearPin(kind,"已从本页清除，未使用的码到期前仍可使用。");
        schedule();
        return;
      }
      if (op === "copy" || op === "bundle") {
        const secret = target.closest(".chat-pin");
        if (secret && !(pins.get(kind)?.deadline > Date.now())) return clearPin(kind,"配对码已过期，请重新生成。");
        const label = target.textContent;
        target.disabled = true;
        try {
          const address = kind === "capture" ? server : group.querySelector(".chat-address code").textContent;
          const value = secret ? secret.querySelector("code").textContent.split("\n").at(-1) : address;
          if (op === "bundle" && (kind !== "capture" || !secret)) return;
          const text = op === "bundle" ? `Studio 地址：${address}\n一次性同步码：${value}` : value;
          await navigator.clipboard.writeText(text);
          target.textContent = op === "bundle" ? "已复制，请到扩展粘贴" : "已复制";
        } catch { target.textContent = "请手动复制"; }
        setTimeout(() => { target.disabled = false; target.textContent = label; },2000);
        return;
      }
      if (busy) return;
      if (op === "status") return send();
      if (op === "disconnect" && kind) {
        if (confirm(`撤销「${scope}」全部${kind === "capture" ? "网页同步" : "只读召回"}授权和相应未使用的码？另一项授权和已保存的记忆会保留。`)) return send("revoke",kind);
      } else if (op === "revoke") {
        if (confirm(`撤销「${scope}」下本人的全部 ChatGPT 网页同步、MCP 召回授权和未使用的配对码？已保存的记忆会保留。`)) return send("revoke");
      } else if (Object.hasOwn(names,op) && !pins.has(op)) {
        const review = op === "capture" && find(".web-review input").checked ? selection : "";
        if (confirm(`为「${scope}」生成一次性${names[op]}？\n` + (op === "recall" ?
          "连接后，允许 ChatGPT 在 30 天内按需读取你的私人记忆片段并发送至 OpenAI。" :
          review ? find(".web-review span").textContent : "在扩展中确认后，只将本人新发的候选短句提交私人审核。"))) return send("grant",op,false,review);
      }
    };
    // Studio hides the document during its session check. Resume once both
    // the tab and this panel are visible, without polling detached editors.
    function visibilityChanged() {
      if (!active()) return disconnect();
      if (document.hidden) {
        clearTimeout(poll);
        lastCheck = 0;
      } else if (visible) send("status",undefined,true);
    }
    function disconnect() {
      observer.disconnect();
      document.removeEventListener("visibilitychange",visibilityChanged);
      visible = false;
      reset();
    }
    const observer = new IntersectionObserver(entries => {
      if (!active()) return disconnect();
      visible = entries.at(-1).isIntersecting;
      if (visible) document.addEventListener("visibilitychange",visibilityChanged);
      else document.removeEventListener("visibilitychange",visibilityChanged);
      if (visible && !document.hidden && Date.now() - lastCheck > 3000) send("status",undefined,true);
      else schedule();
    });
    panel.ontoggle = () => {
      disconnect();
      if (panel.open && live()) {
        observer.observe(panel);
        send();
      }
    };
  }

  function serverUpdates(root, live) {
    const section = root.querySelector("#server-updates");
    const box = section.querySelector("div");
    const states = {unmanaged:"此安装由外部部署工具管理", restricted:"仅服务所有者可管理",
      busy:"更新器正忙，请稍后刷新", stale:"发布信息已变化，请刷新",
      waiting:"等待首次检查", empty:"此渠道暂无发布包", current:"已是当前版本",
      available:"有新版本", manual:"需要手动升级，请核对基础版本、运行依赖和数据迁移",
      installed:"更新完成", rolled_back:"更新未通过，已回滚", error:"检查或更新失败，已保留原版本"};
    const names = {private:"私人版", stable:"稳定版", beta:"Beta 版", idle:"闲时自动更新",
      confirm:"确认后更新", off:"关闭自动检查"};
    const button = (text, id) => `<button type="button" class="action" data-update="${id}">${text}</button>`;
    const select = (label, key, list, val) => `<label>${label} <select name="${key}">${list.map(x =>
      `<option value="${esc(x)}" ${x===val?"selected":""}>${esc(names[x])}</option>`).join("")}</select></label>`;
    let pending = false;
    async function send(op="status", extra={}) {
      if (!live() || pending) return;
      pending = true;
      box.setAttribute("aria-busy","true");
      box.querySelectorAll("button,select").forEach(el => el.disabled = true);
      if (!box.children.length) box.textContent = "正在检查更新状态…";
      try {
        const r = await api("studio/server-update", {op,...extra}, "POST", live);
        if (!live()) return;
        const m = r.release;
        box.innerHTML = `<p role="status">${esc(r.queued?"已排队，请稍后刷新":states[r.state]||"等待检查")}</p>
          ${r.policy?`<p>当前版本 ${esc(r.current)} · ${r.checked?esc(new Date(r.checked*1000).toLocaleString()):"尚未检查"}</p>
          <p>${select("渠道","channel",r.channels,r.policy.channel)} ${select("更新方式","mode",["confirm","idle","off"],r.policy.mode)}</p>
          ${button("保存设置","policy")} ${button("检查更新","check")}
          ${m?`<p>版本 ${esc(m.version)} · ${esc(m.notes)}</p>`:""}
          ${r.state==="available"&&!r.queued?button("备份并更新","approve"):""}`:""}
          ${button("刷新状态","status")}`;
        const status = box.querySelector('[role="status"]'), saved = status.textContent;
        box.onchange = () => {
          const dirty = ["mode","channel"].some(k => box.querySelector(`[name=${k}]`).value !== r.policy[k]);
          box.dataset.dirty = String(dirty);
          box.querySelectorAll("button:not([data-update=policy])").forEach(b => b.disabled = dirty);
          status.textContent = dirty ? "请先保存设置，或改回原选项。" : saved;
        };
        delete box.dataset.dirty;
        box.onclick = e => {
          const action = e.target.closest("button")?.dataset.update;
          if (!action) return;
          if (action==="approve" && !window.confirm("确认备份并更新到 "+m.version+"？服务将短暂重启。")) return;
          send(action, action==="approve"?{release:m}:action==="policy"?
            {mode:box.querySelector("[name=mode]").value,channel:box.querySelector("[name=channel]").value}:{});
        };
      } catch {
        if (live()) box.textContent = "暂时无法获取更新状态，请稍后重新展开。";
      } finally { pending=false; box.removeAttribute("aria-busy"); }
    }
    section.ontoggle = () => { if (section.open && box.dataset.dirty !== "true") send(); };
  }

  function account() {
    const activate = !webStudio && store.can_open_login;
    const password = activate || store.personal_login
      ? `<button type="button" class="action" id="change-member-password">${activate ? "开通个人登录" : "修改个人口令"}</button>`
      : "<small>请通过原登录方式管理口令</small>";
    workspace.mount("account", titles.account, `
      <section id="settingsAccount">
        <h2 class="account-heading">账号与空间</h2>
        <div class="settings-line"><div><small>本人账号</small><strong>${esc(store.user)}</strong></div>${password}</div>
        <div class="settings-line"><div><small>当前空间</small><strong>${esc(store.project)}</strong></div>
          ${action("项目与成员", "spacesDialog", "", "action")}</div>
        <h2 class="account-heading">界面偏好</h2>
        <form id="settings">
          <fieldset><legend>布局</legend>${choices("theme", styles, theme)}</fieldset>
          <fieldset><legend>外观</legend>${choices("mode", modes, mode)}</fieldset>
          <div class="settings-apply"><small role="status"></small><button type="submit" class="primary">应用</button></div>
        </form>
        <h2 class="account-heading">连接与服务</h2>
        <details id="chatgpt-link" class="settings-fold">
          <summary>${I("MessageSquareText")}ChatGPT 网页版</summary>
          <div class="chat-pair">
            <div class="chat-line">
              <strong>${esc(store.user)} · ${esc(store.project)}</strong>
              <button type="button" class="action" data-chat="status">${I("RotateCcw")}刷新授权</button>
            </div>
            <small>同步和召回需分别授权。授权数不代表在线设备数。</small>
            <div class="chat-methods"></div>
            <div class="chat-line">
              <small class="chat-state" role="status"></small>
              <button type="button" class="action" data-chat="revoke" hidden>撤销本空间全部 ChatGPT 连接</button>
            </div>
          </div>
        </details>
        <details id="server-updates" class="settings-fold"><summary>${I("RotateCcw")}服务端更新</summary><div></div></details>
        <details class="local-models settings-fold">
          <summary>${I("Cpu")}本地模型与向量</summary>
          <dl>
            <dt>本地模型</dt><dd>${esc(store.model || "未提供")}</dd>
            <dt>辅助模型</dt><dd>${store.assistant ? esc(store.assistant.model || "未提供") : "未启用"}</dd>
            <dt>向量维度</dt><dd>${esc(store.dimensions ?? "未提供")}</dd>
          </dl>
        </details>
        ${action("退出登录", "logout", "", "muted")}
      </section>`);
    const root = $("#settingsAccount"), live = current(root);
    chatgptPanel(root, live);
    serverUpdates(root, live);
    const change = root.querySelector("#change-member-password");
    if (change) change.onclick = () => { if (live()) changeMemberPassword(); };
    const status = root.querySelector("#settings [role=status]");
    root.querySelector("#settings").onchange = () => { status.textContent = "尚未应用"; };
    task("#settings", async (data, form) => {
      if (!live() || !Object.hasOwn(styles, data.theme) || !Object.hasOwn(modes, data.mode)) return;
      mode = data.mode;
      theme = data.theme;
      workspace.update();
      status.textContent = "正在保存…";
      form.inert = true;
      try {
        const saved = await remember(true);
        if (live()) status.textContent = saved ? "已保存。" : "当前页面已应用，未能确认保存。请重试。";
      } finally {
        form.inert = false;
      }
    });
  }

  function privacyLinks(d) {
    const e = d?.exceptions;
    const protectedCount = Number.isSafeInteger(e?.private) ? `已保护 ${e.private} 条记忆。` : "";
    const link = (cmd, label, hint) => `<button type="button" class="settings-line" data-cmd="${cmd}">
      <span><strong>${label}</strong><small>${hint}</small></span>${I("ChevronRight")}</button>`;
    return `<div id="settingsPrivacy">
      ${link("route private", "仅本地保护", protectedCount + "受保护的内容不发往云端。")}
      ${link("route access", "主动咨询与启动记忆", "设置空间咨询权限和单个凭证的访问范围。")}
      ${link("route projects", "项目例外", "为指定项目单独设置摘要模型。")}
      ${link("route share", "共享管理", "查看共享副本及授权。")}
    </div>`;
  }
  return { category, mount, account, privacyLinks, row, panel, panelRoutes: Object.keys(panels) };
})();
