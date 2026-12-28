"use strict";

// Settings pages share navigation only. Replace the whole editor on
// every route change so a previous page or identity cannot finish into it.
window.eternityxSettings = (() => {
  const titles = {
    settings:"自动记忆",
    clients:"设备与密钥", spaces:"空间与权限", limits:"模型与用量", privacy:"隐私与例外", account:"账户与外观",
  };
  const icons = {settings:"Inbox",
    clients:"KeyRound",spaces:"Users",limits:"Activity",privacy:"ShieldCheck",account:"Settings2"};
  const panels = { plans: "settingsPlans", limits: "settingsLimits", retrieval: "settingsRetrieval",
    daily: "settingsDaily", sota:"settingsSota", advanced: "settingsAdvanced", writing: "settingsWriting", maintenance: "settingsMaintenance" };
  const panel = key => Object.hasOwn(panels, key) ? panels[key] : "";
  const destination = key => ["sota","limits"].includes(key) ? "limits" : panel(key) ? "settings" : key === "private" ? "privacy" : key;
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
    const modelNav = selected === "limits" ? `<nav class="model-pages" aria-label="模型与用量">
      ${[["limits","分工与预算"],["sota","模型与审核"],["stats","用量明细"]].map(([route,title]) =>
        `<button type="button" data-cmd="route ${route}"${key === route ? ' aria-current="page"' : ""}>${title}</button>`).join("")}
    </nav>` : "";
    shell.querySelector("#settingsBody").innerHTML = modelNav + body;
  }

  function current(root) {
    const { user, project } = store, session = token;
    return () => root.isConnected && session === token && store?.user === user && store?.project === project;
  }

  function chatgptPanel(root, live) {
    const panel = root.querySelector("#chatgpt-link"), box = panel.querySelector(".chat-pair");
    const find = selector => box.querySelector(selector);
    const scope = `${store.user} · ${store.project}`;
    const active = () => live() && panel.open;
    let pin, server = "", selection = "";
    let generation = 0, busy = false, poll, visible = false, linked = false, lastCheck = 0;
    const button = (label, op) => `<button type="button" class="action" data-chat="${op}">${label}</button>`;
    function render(origin) {
      server = origin;
      selection = "";
      find(".chat-methods").innerHTML = `<section class="chat-method" data-purpose="capture">
        <div class="chat-line"><h3>网页增量同步</h3><span class="chat-count"></span></div>
        <p>仅提交本对话新发的偏好、决定等短句，进入私人审核。刷新或换对话后停止。</p>
        <small class="chat-progress"></small>
        <details class="chat-instructions">
          <summary>安装与配对</summary>
          <ol>
            <li>先开启自动记忆。<a href="${esc(origin)}/chatgpt/extension.zip" download>下载 Chrome 扩展</a>，解压后在开发者模式下加载。</li>
            <li>复制配对信息。切到已有消息的 ChatGPT 个人对话，再打开扩展粘贴。首页不能开启。</li>
            <li>授权最长 7 天。跳过历史和 AI 回复。请勿用于共享账号、群聊或临时聊天。</li>
          </ol>
        </details>
        <label class="web-review" hidden><input type="checkbox"><span></span></label>
        <div class="chat-line chat-actions">${button("生成配对信息","capture")}</div>
        <small role="status"></small>
        <div class="chat-pin"></div>
      </section>`;
    }
    function clearPin(message = "") {
      clearTimeout(pin?.timer);
      pin = null;
      if (!find(".chat-method")) return;
      find(".chat-pin").replaceChildren();
      find('.chat-method [role="status"]').textContent = message;
      find('[data-chat="capture"]').hidden = false;
      find(".web-review").hidden = !selection;
      find(".web-review input").checked = false;
    }
    function showPin(value, count, deadline) {
      const container = find(".chat-pin");
      find('[data-chat="capture"]').hidden = true;
      const until = new Date(deadline).toLocaleTimeString("zh-CN",{hour12:false});
      find('.chat-method [role="status"]').textContent = `一次性同步码 · ${until} 前使用`;
      container.innerHTML = `<small>含服务器地址和同步码。在目标对话的扩展中粘贴一次即可。</small>
        <div class="chat-line">${button("复制配对信息","bundle")}${button("收起并清除","hide")}</div>
        <details><summary>手动填写</summary><code></code></details>
        <small>5 分钟有效。请勿发到对话中。收起只清除本页显示，未使用的码到期前仍可使用。</small>`;
      const address = server;
      const text = `EternityX Memory 地址：${address}\n一次性同步码：${value}`;
      container.querySelector("code").textContent = text;
      const timer = setTimeout(() => {
        clearPin("同步码已过期，请重新生成。");
        schedule();
      }, deadline - Date.now());
      pin = {count,deadline,timer,text};
    }
    function schedule() {
      clearTimeout(poll);
      if (!active() || !visible || document.hidden || busy || (!linked && !pin)) return;
      poll = setTimeout(() => {
        if (active() && visible && !document.hidden) send("status",true);
      }, pin ? 6000 : 60000);
    }
    function reset() {
      ++generation;
      busy = linked = false;
      lastCheck = 0;
      clearTimeout(poll);
      clearPin();
      find(".chat-methods").replaceChildren();
      find('[data-chat="revoke"]').hidden = true;
      find('[data-chat="status"]').disabled = false;
      find(".chat-state").textContent = "";
    }
    async function send(op = "status", quiet = false, review = "") {
      if (!active() || busy) return;
      const request = generation, start = Date.now();
      const current = () => active() && generation === request;
      const state = find(".chat-state");
      busy = true;
      clearTimeout(poll);
      const controls = box.querySelectorAll('button[data-chat]:not([data-chat="bundle"],[data-chat="hide"])');
      controls.forEach(b => b.disabled = true);
      if (!quiet) state.textContent = op === "grant" ? "正在生成…" : op === "revoke" ? "正在撤销…" : "正在核对授权…";
      try {
        const data = await api("studio/chatgpt",{op,purpose:"capture",consent:op==="grant",confirm:op==="revoke",...(review ? {review} : {})},"POST",current);
        if (!current()) return;
        if (!data.enabled) {
          reset();
          state.textContent = "请先配置 EternityX Memory HTTPS 访问，再刷新授权。";
          return;
        }
        if (!find(".chat-method") || server !== data.origin) {
          clearPin();
          render(data.origin);
        }
        const opt = find(".web-review");
        if (selection !== (data.review?.selection || "")) opt.querySelector("input").checked = false;
        selection = data.review?.selection || "";
        opt.hidden = !selection || !!pin || !!data.pin;
        opt.querySelector("span").textContent = selection ?
          `允许 ${data.review.model} 审核本次连接的新短句并自动保存通过的私人记忆${data.review.plain ? "（局域网明文传输）" : ""}。不向云端转交。` : "";
        const links = data.links.filter(x => x.purpose === "capture"), count = links.length;
        linked = count > 0;
        lastCheck = Date.now();
        find(".chat-count").textContent = count ? `${count} 个未到期授权` : "暂无授权";
        const expires = Math.min(...links.map(x => x.expires)) * 1000;
        const until = count && Number.isFinite(expires) ? `${count > 1 ? "最早" : ""}${new Date(expires).toLocaleString("zh-CN",{hour12:false})} 到期。` : "";
        find(".chat-progress").textContent = !count ? "" : until +
          `已核对 ${links.reduce((n,x) => n+x.cursor,0)} 条候选。是否开启以扩展 ON 为准。`;
        if (op === "revoke") clearPin();
        else if (pin && count > pin.count) clearPin("已检测到新增授权，配对码已收起。");
        if (op === "grant" && data.pin) showPin(data.pin,count,start+300000);
        find('[data-chat="revoke"]').hidden = !linked && !pin;
        state.textContent = op === "revoke" ? "已撤销网页同步授权和未使用的码。" :
          `上次核对 ${new Date(lastCheck).toLocaleTimeString("zh-CN",{hour12:false})}`;
      } catch {
        if (!current()) return;
        if (op === "status" || op === "revoke") reset();
        state.textContent = op === "revoke" ? "无法确认撤销结果，请刷新授权。" :
          op === "grant" ? "未能生成同步码。请检查自动记忆是否已开启且未暂停。" :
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
      if (op === "hide") {
        clearPin("已从本页清除，未使用的码到期前仍可使用。");
        schedule();
        return;
      }
      if (op === "bundle") {
        if (!(pin?.deadline > Date.now())) return clearPin("同步码已过期，请重新生成。");
        const label = target.textContent;
        target.disabled = true;
        try {
          await navigator.clipboard.writeText(pin.text);
          target.textContent = "已复制，请到扩展粘贴";
        } catch { target.textContent = "请手动复制"; }
        setTimeout(() => { target.disabled = false; target.textContent = label; },2000);
        return;
      }
      if (busy) return;
      if (op === "status") return send();
      if (op === "revoke") {
        if (confirm(`撤销「${scope}」下本人的全部网页同步授权和未使用的同步码？已保存的记忆会保留。`)) return send("revoke");
      } else if (op === "capture" && !pin) {
        const review = find(".web-review input").checked ? selection : "";
        if (confirm(`为「${scope}」生成一次性同步码？\n` + (review ? find(".web-review span").textContent :
          "在扩展中确认后，只将本人新发的候选短句提交私人审核。"))) return send("grant",false,review);
      }
    };
    // Studio hides the document during its session check. Resume once both
    // the tab and this panel are visible, without polling detached editors.
    function visibilityChanged() {
      if (!active()) return disconnect();
      if (document.hidden) {
        clearTimeout(poll);
        lastCheck = 0;
      } else if (visible) send("status",true);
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
      if (visible && !document.hidden && Date.now() - lastCheck > 3000) send("status",true);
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

  function spaces() {
    const link = (cmd, title, hint, icon) => `<button type="button" class="settings-line" data-cmd="${cmd}">
      ${I(icon)}<span><strong>${title}</strong><small>${hint}</small></span>${I("ChevronRight")}</button>`;
    workspace.mount("spaces", titles.spaces, `<section id="settingsSpaces">
      <h2 class="account-heading">空间与权限</h2>
      ${link("spacesDialog","项目与成员","切换空间、查看成员或管理成员资格。","Users")}
      ${link("route share","共享副本","查看已分享的经验和共享授权。","Share2")}
      ${link("route access","客户端授权","管理主动咨询、启动记忆和本地巡检。","ShieldCheck")}
    </section>`);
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
          ${action("空间与权限", "route spaces", "", "action")}</div>
        ${!store.guideAllowed || store.sharedOnly ? "" : `<div class="settings-line">
          <div><strong>使用引导</strong><small>外观、模型、记忆策略与 Agent 配对</small></div>
          ${action(["active","later"].includes(store.guide?.state) ? "继续引导" : "重新开始", "route guide", "ArrowRight", "action")}
        </div>`}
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
            <small>扩展不读取记忆库。授权数不代表在线设备数。</small>
            <div class="chat-methods"></div>
            <div class="chat-line">
              <small class="chat-state" role="status"></small>
              <button type="button" class="action" data-chat="revoke" hidden>撤销网页同步</button>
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
      ${link("route spaces", "空间与权限", "管理成员、共享副本与客户端授权。")}
      ${link("route projects", "项目例外", "为指定项目单独设置摘要模型。")}
    </div>`;
  }
  return { category, mount, account, spaces, privacyLinks, row, panel, panelRoutes: Object.keys(panels) };
})();
