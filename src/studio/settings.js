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
    const panel=root.querySelector("#chatgpt-link"), box=panel.querySelector("div");
    let busy=false,expiry;
    const button=(name,op)=>`<button type="button" class="action" data-chat="${op}">${name}</button>`;
    async function send(op="status",purpose) {
      if(!live() || busy) return;
      busy=true;
      try {
        const data=await api("studio/chatgpt",{op,purpose,consent:op==="grant",confirm:op==="revoke"},"POST",live);
        if(!live() || !panel.open) return;
        if(!data.enabled) { box.textContent="请先配置 Studio HTTPS 访问。"; return; }
        const mcp=data.links.filter(x=>x.purpose==="recall").length;
        const captures=data.links.filter(x=>x.purpose==="capture");
        clearTimeout(expiry);
        box.innerHTML=`<p>当前空间 · 召回授权 ${mcp} 个，网页同步授权 ${captures.length} 个，已核对 ${captures.reduce((n,x)=>n+x.cursor,0)} 条候选。</p>
          <h3>1 · 按需召回</h3>
          <p>在 ChatGPT 中添加自定义 MCP 服务器，选择 OAuth。连接后，ChatGPT 可按主题读取本空间的私人记忆片段，每次最多三条，有效期 30 天。</p>
          <code style="overflow-wrap:anywhere">${esc(data.origin)}/chatgpt/mcp</code>
          <p>${button("生成召回码","recall")}</p>
          <h3>2 · 增量记忆</h3>
          <p>先开启自动记忆。<a href="${esc(data.origin)}/chatgpt/extension.zip" download>下载浏览器扩展</a>，解压后在 Chrome 扩展程序中加载。打开个人对话，点击扩展，填入以下服务地址和同步码。</p>
          <code>${esc(data.origin)}</code>
          <p>仅限当前对话之后新发出的短句，进入私人审核。刷新或切换对话后停止，最长 7 天。请勿在共用账号或临时聊天中开启。</p>
          ${button("生成同步码","capture")}
          ${data.pin?`<p role="status">${purpose==="capture"?"同步":"召回"}码 · 5 分钟有效，仅用于本人连接，不要发给 AI。<br><code>${esc(data.pin)}</code></p>`:""}
          <p>${button("刷新","status")} ${button("撤销本空间全部 ChatGPT 连接","revoke")}</p>`;
        if(data.pin) expiry=setTimeout(()=>{if(live()) box.querySelector("[role=status]")?.remove();},300000);
      } catch { if(live()) box.textContent="无法操作，请核对私人空间、自动记忆授权和暂停状态后重新展开。"; }
      finally {busy=false;}
    }
    box.onclick=e=>{
      const op=e.target.closest("button")?.dataset.chat;
      if(op==="status") return send();
      if(op==="revoke") {
        if(confirm("撤销当前空间全部 ChatGPT 连接和未使用的配对码？")) send("revoke");
      } else if(["recall","capture"].includes(op) && confirm(op==="recall"?
          "允许 ChatGPT 在 30 天内按需获取本空间的私人记忆片段？这些片段将发送至 OpenAI。":
          "允许本人浏览器扩展将当前个人对话的新短句提交给本空间的私人审核队列？")) send("grant",op);
    };
    panel.ontoggle=()=>{ if(panel.open) send(); else {clearTimeout(expiry);box.replaceChildren();} };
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
        box.onclick = e => {
          const action = e.target.closest("button")?.dataset.update;
          if (!action) return;
          if (action==="approve" && !window.confirm("确认备份并更新到 "+m.version+"？服务将短暂重启。")) return;
          send(action, action==="approve"?{release:m}:action==="policy"?
            {mode:box.querySelector("[name=mode]").value,channel:box.querySelector("[name=channel]").value}:{});
        };
      } catch {
        if (live()) box.textContent = "暂时无法获取更新状态，请稍后重新展开。";
      } finally { pending=false; }
    }
    section.ontoggle = () => { if (section.open) send(); };
  }

  function account() {
    const activate = !webStudio && store.can_open_login;
    const password = activate || store.personal_login
      ? `<button type="button" class="action" id="change-member-password">${activate ? "开通个人登录" : "修改个人口令"}</button>`
      : "<small>当前登录方式不支持修改个人口令。</small>";
    workspace.mount("account", titles.account, `
      <section id="settingsAccount">
        <div class="settings-line"><div><small>本人账号</small><strong>${esc(store.user)}</strong></div>${password}</div>
        <div class="settings-line"><div><small>当前空间</small><strong>${esc(store.project)}</strong></div>
          ${action("空间与成员", "spacesDialog", "", "action")}</div>
        <form id="settings">
          <fieldset><legend>布局</legend>${choices("theme", styles, theme)}</fieldset>
          <fieldset><legend>外观</legend>${choices("mode", modes, mode)}</fieldset>
          <div class="settings-apply"><small role="status"></small><button type="submit" class="primary">应用</button></div>
        </form>
        <details id="chatgpt-link" class="settings-fold"><summary>ChatGPT 网页版</summary><div></div></details>
        <details id="server-updates" class="settings-fold"><summary>服务端更新</summary><div></div></details>
        <details class="local-models settings-fold">
          <summary>本地模型与向量</summary>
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
    const status = root.querySelector("[role=status]");
    root.querySelector("form").onchange = () => { status.textContent = ""; };
    task("#settings", async (data, form) => {
      if (!live() || !Object.hasOwn(styles, data.theme) || !Object.hasOwn(modes, data.mode)) return;
      mode = data.mode;
      theme = data.theme;
      workspace.update();
      status.textContent = "正在保存…";
      form.inert = true;
      try {
        const saved = await remember();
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
