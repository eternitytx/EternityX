"use strict";

// Device names and agent names are display metadata. Only the service's scoped
// host ID (or one specific device key) can group independently issued clients.
window.eternityxDevices = (() => {
  const validId = id => typeof id === "string" && /^[a-f0-9]{32}$/.test(id);
  const labels = {codex:"Codex",hermes:"Hermes",mcp:"MCP",api:"API"};
  const parts = values => values.filter(Boolean).map(esc).join(" · ");
  const channel = c => c.host?.harness || c.channel || "api";
  const program = c => c.program || c.host?.program ||
    (c.host?.origin==="declared" && Object.hasOwn(labels,c.host.harness) ? labels[c.host.harness] : "");
  const agent = c => c.agent || c.host?.agent || "";
  const computer = c => c.host?.origin==="operator" ? "通用 API" : c.host?.computer || c.computer || c.device || "";
  const family = c => {
    const kind = channel(c);
    if (kind === "codex" || kind === "hermes") return labels[kind];
    return program(c) || (Object.hasOwn(labels,kind) ? labels[kind] : "其他");
  };
  const title = c => parts([...new Set([
    c.host && (program(c) || family(c)), c.host && agent(c), c.client || c.name,
  ])]);
  const date = value => {
    const d = new Date(typeof value === "number" ? value * 1000 : value);
    return value && Number.isFinite(+d) ? fmt(d) : "";
  };
  const hostKey = h => validId(h) ? "host-" + h : "";
  function groups(rows, keys = []) {
    const devices = new Map(), assigned = new Map();
    function get(key, name, host = {}) {
      if (!devices.has(key)) devices.set(key, {
        key, name:"", system:"", hardware:"", alias:"", keys:[], apps:new Map(), count:0,
        unknown:key==="unknown", verified:key.startsWith("host-") && !host.origin,
        declared:host.origin==="declared", operator:host.origin==="operator",
      });
      const group = devices.get(key);
      group.name ||= name;
      group.system ||= host.system || "";
      group.hardware ||= host.hardware || "";
      return group;
    }
    for (const key of keys) {
      const group = get(hostKey(key.host_id) || "key-" + key.id,key.computer,key);
      group.keys.push(key);
      for (const child of key.clients) assigned.set(child.id,group);
    }
    rows.forEach((c,index) => {
      const name = computer(c);
      const id = hostKey(c.host?.id) || (name ? "client-" + c.id : "unknown");
      const group = assigned.get(c.id) || get(id,name,c.host);
      if (!group.name) group.name = name;
      if (c.device && !group.name.includes(c.device)) group.alias ||= c.device;
      const app = family(c);
      const appKey = app.toLowerCase();
      if (!group.apps.has(appKey)) group.apps.set(appKey,{name:app,connections:[]});
      group.apps.get(appKey).connections.push({c,index});
      group.count++;
    });
    const rank = c => c.effective ? 0 : c.paired ? 1 : c.enabled ? 2 : c.channel === "api" ? 4 : 3;
    const result = Array.from(devices.values());
    for (const g of result) {
      if (!g.name) g.name = g.unknown ? "未关联设备" : g.keys[0]?.label || "设备名未知";
      g.apps = [...g.apps.values()].sort((a,b)=>a.name.localeCompare(b.name,"zh-CN",{numeric:true}));
      for (const app of g.apps) app.connections.sort((a,b) =>
        rank(a.c)-rank(b.c) || agent(a.c).localeCompare(agent(b.c),"zh-CN",{numeric:true}) || a.index-b.index);
    }
    // A later heartbeat must not reorder the controls under the pointer.
    return result.sort((a,b) => Number(a.unknown)-Number(b.unknown) || Number(a.operator)-Number(b.operator) ||
      Number(b.verified)-Number(a.verified) || (a.verified && b.verified
        ? a.name.localeCompare(b.name,"zh-CN",{numeric:true}) || a.key.localeCompare(b.key) : 0));
  }

  // The consent, diagnostics and profile editors share the same hierarchy.
  // Keep the original array index for commands that operate by index.
  function sectioned(rows, view, {fold=false,focus=""}={}) {
    return groups(rows).map(g=>{
      const grouped = g.verified || g.unknown || g.declared || g.operator;
      const content = g.apps.map(app=>{
        const inner = app.connections.map(({c,index})=>view(c,index,grouped,app)).join("");
        return grouped && app.connections.length > 1 && !g.unknown
          ? `<div class="host-family"><strong>${esc(app.name)}</strong>${inner}</div>` : inner;
      }).join("");
      if (!grouped) return content;
      const title = `${esc(g.name)} <small>${g.declared?"本人指定 · ":""}${g.count} 个连接</small>`;
      if (fold && g.unknown) {
        const open = g.apps.some(a=>a.connections.some(({c})=>c.id===focus));
        return `<details class="host-block" ${open?"open":""}><summary>${title}</summary>${content}</details>`;
      }
      return `<div class="host-block"><h4>${title}</h4>${content}</div>`;
    }).join("");
  }

  function capture(overview, c) {
    if (c.channel === "mcp") return "通用 MCP 不自动采集";
    if (!c.grant || !overview) return "采集状态未知";
    if (c.channel === "api" && !c.enabled && !c.updated) return "仅 API 接入";
    if (overview.mode === "paused") return "空间已暂停";
    if (overview.exceptions.capture === false) return "空间采集已关闭";
    if (c.enabled === false) return c.updated ? "此连接已关闭" : "未授权采集";
    if (c.effective) return c.channel === "api" ? "可提交候选" : "可采集";
    if (c.paired === false && c.channel !== "api") return "待配对或配对已失效";
    return c.effective === false ? "当前不可采集" : "采集状态未知";
  }
  function keyPanel(d, group) {
    const tail = d.id.slice(-6);
    const label = d.label && d.label !== group.name ? d.label + " · " : "";
    return `<div class="device-card"><details data-key-id="${d.id}" data-key-name="${esc(group.name)}">
      <summary>${I("KeyRound")}${esc(label || (!d.computer && d.label ? d.label + " · " : ""))}管理密钥 · ${tail} ${I("ChevronRight")}</summary>
      <div class="device-head"><div>
        <small>密钥创建于 ${date(d.created) || "未知时间"} · 最近接入 ${date(d.last_seen) || "暂无记录"}</small></div>
        <div class="device-tools"><button class="action" data-device="rotate">轮换密钥</button>
        <button class="danger" data-device="revoke">撤销密钥</button></div></div>
    </details></div>`;
  }

  // A shared label in an older log cannot identify one of two credentials.
  function previous(group) {
    const h = group.apps[0]?.connections[0]?.c.host;
    if (!h?.prior_count) return "";
    const summary = `按名称统计，归组前检索 ${Number(h.prior_count).toLocaleString("zh-CN")} 次，最近 ${date(h.prior_last)}`;
    return `<small class="device-history">${esc(summary)}${group.declared ? "。历史记录无法区分同名凭证。" : "。"}</small>`;
  }
  function syncStatus(c) {
    const v = c.sync;
    const labels = {current:"已是最新", available:"可升级", required:"需要升级", blocked:"安全更新 · 同步已暂停", ahead:"高于服务端发布版"};
    const state = v && Object.hasOwn(labels, v.state) ? labels[v.state] : "未上报";
    const versions = v?.current ? " · " + esc(v.current) : "";
    const latest = v?.latest ? " · 最新 " + esc(v.latest) : "";
    const help = v?.reported ? "最近上报 " + date(v.reported) : "请在该设备更新或启用同步插件";
    return `<small title="${esc(help)}">Memory Sync${versions}${latest} · <b>${state}</b></small>`;
  }
  function render(list, devices, overview, clients = []) {
    // Only a full credential ID can join access, activity and device records.
    const credentials = new Map(clients.filter(c=>validId(c.id)).map(c=>[c.id,c]));
    const free = new Map((overview?.connections || []).map(c=>[c.id,{...c,grant:true}]));
    const children = (devices||[]).flatMap(d=>d.clients.map(child=>{
      const c = free.get(child.id);
      free.delete(child.id);
      return {...c,...child,program:child.program||c?.program,agent:child.agent||c?.agent,key:d.id};
    }));
    const rows = [...children,...free.values()];
    for (const c of rows) {
      c.credential = credentials.get(c.id);
      credentials.delete(c.id);
    }
    // Private read-only credentials and older servers can have no capture row.
    for (const credential of credentials.values()) rows.push({...credential,credential});
    const all = groups(rows,devices||[]);
    const old = new Map([...list.querySelectorAll("details[data-fold],details[data-key-id]")]
      .map(d=>[d.dataset.fold || d.dataset.keyId,d.open]));
    function row(c, app, first, group) {
      const title = program(c), grant = c.credential;
      const state = grant?.access==="read" ? "只读 · 不自动采集" : capture(overview,c);
      const info = date(c.activity?.received);
      const firstSeen = date(c.first_seen), last = date(c.last_seen), created = date(grant?.created);
      const display = (group.unknown || group.operator) && c.client || app.name;
      const more = parts([title && title !== display && title, !title && !group.verified && !grant &&
        (c.channel==="api" ? "API 凭证" : "客户端未知"), c.version]);
      const name = first ? `<b>${esc(display)}</b>${more?`<small>${more}</small>`:""}` : "";
      const profile = parts([!first && title && title !== program(app.connections[0].c) && title,
        agent(c) || (c.channel && !["api","mcp"].includes(c.channel) && "Agent 未知"), !first && c.version]);
      const id = parts([!c.key && c.client!==display && c.client, "凭证尾号 " + c.id.slice(-6),
        c.key && group.keys.length>1 && "密钥 " + c.key.slice(-6)]);
      const scope = grant && parts([grant.network ? "网络" : "本机",grant.access==="write" ? "读写" : "只读",
        grant.private ? "含个人记忆" : "仅项目共享",grant.auto && "允许自动共享"]);
      const report = info ? "最近上报 " + info : group.declared || group.operator ?
        c.host.last_ok ? parts(["最近 " + (c.host.transport || "调用"), date(c.host.last_ok)]) : "归组后暂无调用" :
        c.grant && !last ? "暂无上报记录" : "";
      const canConsult = grant ? !!grant.private : c.key || c.grant;
      return `<div class="device-client${c.key?"":" device-standalone"}" data-connection="${c.id}">
        <div class="harness-name">${name}</div>
        <div class="harness-agent">${profile?`<span>${profile}</span>`:""}<small>${id}</small>
          ${scope?`<small>${scope}</small>`:""}
          ${created?`<small>签发于 ${esc(created)}</small>`:""}
          ${canConsult?`<div data-credential="${c.id}">正在核对咨询授权…</div>`:"<small>仅共享凭证不支持私人咨询</small>"}</div>
        <div class="harness-state"><span class="${state==="可采集"?"device-active":""}">${state}</span>
          ${firstSeen?`<small>首次接入 ${esc(firstSeen)}</small>`:""}
          ${last?`<small>最近接入 ${esc(last)}</small>`:""}
          ${report?`<small>${report}</small>`:""}${c.grant || c.key || c.sync ? syncStatus(c) : ""}</div>
        <div class="device-controls">
          ${c.grant && c.channel!=="mcp" ? action("管理连接","learning clients "+c.id,"","action") : ""}
          ${canConsult?`<button type="button" class="action" data-consult="${c.id}">咨询授权</button>`:""}
          ${grant?action("撤销凭证","revokeClient "+c.id,"","danger"):""}
        </div>
      </div>`;
    }
    function device(g) {
      const details = g.declared ? "本人指定用途 · 安装待核对" : parts([g.alias && g.alias!==g.name && g.alias,g.system]);
      const connectionCount = `${g.count} 个连接`;
      const name = g.keys.length && !g.count && !g.verified ? g.keys[0].label || "待接入设备" : g.name;
      const info = g.unknown ? "" : g.count ? `${g.apps.length} 个客户端 · ${connectionCount}` : "待接入";
      const body = g.apps.map(app=>{
        if (g.unknown) return app.connections.map(({c})=>row(c,app,true,g)).join("");
        if (g.operator || g.declared) return `<div class="harness-group" data-harness="${esc(app.name)}">
          ${app.connections.map(({c},i)=>row(c,app,i===0 || g.operator,g)).join("")}</div>`;
        const [primary,...rest] = app.connections;
        return `<div class="harness-group" data-harness="${esc(app.name)}">
          ${row(primary.c,app,true,g)}
          ${rest.length?`<details class="harness-more" data-fold="${g.key}-app-${esc(app.name)}">
            <summary>${I("ChevronRight")}其他 ${rest.length} 个 ${esc(app.name)} 配置</summary>
            ${rest.map(({c})=>row(c,app,false,g)).join("")}
          </details>`:""}</div>`;
      }).join("");
      if (g.unknown) return `<details class="device-unlinked device-previous" data-fold="unknown">
        <summary>${I("ChevronRight")}未关联设备 · ${g.count} 个凭证</summary>
        <small>这些凭证尚无可核对的设备绑定。</small>${body}</details>`;
      if (g.operator) return `<details class="device-service" data-fold="${g.key}">
        <summary>${I("ChevronRight")}通用 API · 个人 HTTP 凭证</summary>
        ${body}${previous(g)}</details>`;
      return `<details class="device-host${g.keys.length?"":" device-previous"}" data-fold="${g.key}" open>
        <summary class="host-title">
          ${I("Monitor")}<span title="${esc(g.hardware)}"><b>${esc(name)}</b>${details?`<small>${details}</small>`:""}</span>
          <span class="host-count">${info}</span>${I("ChevronRight")}
        </summary>
        <div class="device-body">${body || '<small>等待设备接入。请在设备上完成提示词中的步骤。</small>'}
        ${g.declared?previous(g):""}${g.keys.map(d=>keyPanel(d,g)).join("")}</div>
      </details>`;
    }
    const hosts = all.filter(g => !g.unknown && !g.operator);
    const summary = hosts.length > 1 ? `<div class="device-summary">
      <small>设备连接 ${hosts.reduce((n,g) => n + g.count, 0)} 个 · 设备密钥 ${devices ? devices.length + " 个" : "未知"}</small>
      <button type="button" class="action"></button></div>` : "";
    const content = all.map(device).join("");
    list.innerHTML = content ? summary + `<div class="device-inventory">${content}</div>` :
      (devices && overview ? '<p class="description">还没有设备或连接。请在新设备上使用一次性配对码。</p>' : "");
    for (const d of list.querySelectorAll("details")) {
      const k = d.dataset.fold || d.dataset.keyId;
      if (old.has(k)) d.open = old.get(k);
    }
    if (summary) {
      const toggle = list.querySelector(".device-summary button");
      const panels = [...list.querySelectorAll(".device-host")];
      const expanded = () => panels.some(panel => panel.open);
      const update = () => { toggle.textContent = expanded() ? "收起全部设备" : "展开全部设备"; };
      toggle.onclick = () => {
        const open = !expanded();
        for (const panel of panels) panel.open = open;
        update();
      };
      for (const panel of panels) panel.ontoggle = update;
      update();
    }
    return all;
  }
  return {groups,sectioned,computer,program,agent,family,title,render};
})();
