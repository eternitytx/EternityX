"use strict";
// Only these names can appear in history. Tickets, filters and content stay out of URLs.
const workspace = (() => {
  // Destinations remain independent hash routes, even when they share a section.
  // Keep every deep link addressable, but give each exactly one sidebar parent.
  const entries = [
    ["home", "首页", "House"],
    ["guide", "开始使用"],
    ["list", "记忆", "List"],
    ["projects", "项目", "FolderOpen"],
    ["library", "资料库", "Files"],
    ["map", "记忆图谱"],
    ["atlas", "记忆目录", null, "graph", "life"],
    ["images", "图片检索"],
    ["chat", "问记忆"],
    ["reviews", "审核记录"],
    ["batches", "整理建议"],
    ["desk", "全部活动", "History", "learning", "jobs", "stats", "events"],
    ["calls", "召回记录"],
    ["curator", "手动整理"],
    ["conflicts", "冲突核对"],
    ["share", "共享副本"],
    ["access", "客户端授权"],
    ["policy", "策略实验"],
  ];
  const mainRoutes = ["home", "list", "projects", "library"];
  const spacePages = ["access", "share"];
  const activityTitles = {learning:"最近学习", jobs:"任务队列", stats:"用量统计", events:"活动审计"};
  const parentOf = id => spacePages.includes(id) || id === "policy" ? "settings" : ["map", "atlas", "chat"].includes(id) ? "list" :
    ["desk", "reviews", "calls", "curator", "conflicts", "batches"].includes(id) ? "desk" :

    id === "images" ? "library" : mainRoutes.includes(id) || id === "settings" ? id : "home";
  const memory = ["map", "list", "calls"];
  const consoleRoutes = {
    ask: "assistant",
    jobs: "settings",
    ...Object.fromEntries(window.eternityxSettings.panelRoutes.map(key => [key,key])),
    privacy: "privacy",
    private: "private",
  };
  const entry = (key) => window.eternityxSettings.category(key) ? ["settings", "设置"] :
    entries.find(([id, , , ...more]) => id === (key === "assistant" ? "chat" : key) || more.includes(key));
  const deskRoute = (tab) => (tab === "home" ? "desk" : tab);
  const deskTabs = (tab) => {
    const [id, , , ...more] = entry(tab === "batches" ? "desk" : deskRoute(tab));
    if (id === "desk") more.splice(1, 0, "batches");
    return [id === "desk" ? "home" : id, ...more];
  };
  let current = "",
    pending = "",
    previousMemory = "",
    lastView = "list",
    privacyDetail = "",
    homeRequest = 0;
  const mobile = matchMedia("(max-width: 1020px)");
  const page = () => document.getElementById("page");
  // Only URLs in the release template are allowed. The HTTPS portal fingerprints
  // them together with this file, so a late navigation cannot mix two releases.
  const modules = document.getElementById("studioModules").content;
  const loads = new Map();
  let navigation = 0;
  let requested = new URLSearchParams(location.search).get("guide");
  let guideStyle;
  function loadGuide() {
    if (!guideStyle) guideStyle = new Promise((resolve, reject) => {
      const link = modules.querySelector("link").cloneNode();
      link.onload = resolve;
      link.onerror = () => { link.remove(); guideStyle = null; reject(new Error("无法载入样式")); };
      document.head.append(link);
    });
    return Promise.all([guideStyle, loadPart("guide")]);
  }
  function loadPart(name) {
    if (loads.has(name)) return loads.get(name);
    const loading = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = modules.querySelector('[data-part="' + name + '"]').getAttribute("src");
      script.onload = () => resolve();
      script.onerror = () => {
        script.remove();
        reject(new Error("页面组件加载失败，请重试。"));
      };
      document.head.append(script);
    }).catch(error => {
      loads.delete(name);
      throw error;
    });
    loads.set(name, loading);
    return loading;
  }
  function prepare() {
    return Promise.all(["network", "devices", "automation", "learning"].map(loadPart));
  }
  // Keep the synchronous page APIs after the first visit. A stale download
  // must never reopen an editor over a new route, session or project.
  for (const [name, entryPoint] of Object.entries({
    guide:"eternityxGuide", desk:"eternityxDesk", images:"eternityxImages", control:"agentConsole", agent:"openCurator",
  })) {
    const open = async (...args) => {
      if (!store || !token) return;
      const request = ++navigation, session = token, {project, user} = store;
      const dialog = modal.open && modal.firstElementChild;
      const live = () => request === navigation && session === token &&
        store?.project === project && store?.user === user;
      try {
        await (name === "guide" ? loadGuide() : loadPart(name));
        if (window[entryPoint] === open) throw new Error("无法打开组件");
      } catch {
        if (!live()) return;
        if (current) return notice("页面加载失败，请重新打开。");
        page().innerHTML = '<p role="alert">暂时无法加载此页面。</p><button class="action">重试</button>';
        page().querySelector("button").onclick = () => { if (live()) open(...args); };
        return;
      }
      if (live() && (dialog ? modal.open && modal.firstElementChild === dialog : !modal.open))
        return window[entryPoint](...args);
    };
    window[entryPoint] = open;
  }
  function reset() {
    ++navigation;
    branches.leave(true);
    clearTimeout(timer);
    ++homeRequest;
    lastView = "list";
    current = pending = previousMemory = privacyDetail = "";
    document.title = "EternityX Studio · 永恒记忆";
    $("#app").replaceChildren();
  }
  function initial(fragment) {
    if (!entry(fragment)) return false;
    if (!store) pending = fragment;
    return true;
  }
  function init() {
    $("#app").innerHTML = `<div id="shell"><header></header>
      <div id="rail"></div><button id="veil" data-cmd="menu" aria-label="收起目录" tabindex="-1"></button>
      <nav id="mdNav" aria-label="快捷导航"></nav><div id="memory" hidden></div><section id="page" tabindex="-1" role="main"></section></div>`;
    // An explicit link always wins. New accounts have no saved memory view.
    const preferred = store.prefs.view;
    lastView = preferred === 0 ? "map" : "list";
    const explicit = requested;
    requested = null;
    const offer = !store.sharedOnly && store.guideAllowed && (explicit || (!pending && store.guide?.state === "active"));
    const start = offer ? "guide" : pending || (Number.isInteger(preferred) && memory[preferred]) || "home";
    pending = "";
    current = "";
    history.replaceState(null, "", location.pathname + "#" + start);
    navigate(start, explicit);
  }
  function menu(open = !$("#shell")?.classList.contains("expanded")) {
    const shell = $("#shell");
    if (!shell) return;
    open = mobile.matches && open;
    const returnFocus = $("#rail").contains(document.activeElement);
    if (!open && !shell.classList.contains("expanded") &&
        $("#rail").inert === mobile.matches && $("#openMenu").getAttribute("aria-expanded") === "false" &&
        !$("header").inert && !$("#memory").inert) return;
    shell.classList.toggle("expanded", open);
    $("#rail").inert = mobile.matches && !open;
    for (const node of [page(), $("#memory"), $("header"), $("#mdNav")]) node.inert = open;
    $("#openMenu").setAttribute("aria-expanded", String(open));
    if (open) {
      const chosen = $("#rail [aria-current]");
      chosen?.focus();
    }
    else if (returnFocus && mobile.matches) $("#openMenu").focus();
  }
  mobile.addEventListener("change", () => menu(false));
  function destinations(parent, routes = mainRoutes) {
    return routes.map(key => {
      const [id, name, icon] = entry(key);
      const route = id === "list" ? lastView : id;
      return `<button data-cmd="route ${route}" class="dest-${id}" ${parent === id ? 'aria-current="page"' : ""}>
        ${I(icon)}<span>${name}</span></button>`;
    }).join("");
  }
  // Only a color name is stored locally. Account preferences still own layout and contrast mode.
  const palettes = { auto:"默认", iris:"鸢尾", ocean:"海蓝", jade:"青玉", rose:"莓果", amber:"琥珀" };
  function usePalette(key) {
    document.documentElement.dataset.palette = Object.hasOwn(palettes,key) ? key : "auto";
  }
  try { usePalette(localStorage.getItem("eternityx.appearance")); } catch { usePalette("auto"); }

  function paletteMenu() {
    const selected = document.documentElement.dataset.palette;
    return `<button type="button" id="mdColor" popovertarget="mdPalette" aria-label="主题色" title="主题色">
      <svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><path d="M12 3a9 9 0 1 0 0 18c2.2 0 2.7-1.6 1.8-3.1-1-1.6.2-3.2 2-3.2h1.9c5.5 0 4.5-11.7-5.7-11.7Z"/><g fill="currentColor" stroke="none"><circle cx="7" cy="12.2" r="1.35"/><circle cx="10" cy="8.2" r="1.35"/><circle cx="15.2" cy="8.4" r="1.35"/></g></svg></button>
      <div popover id="mdPalette" role="group" aria-label="主题色">
      <h2>主题色</h2><div>${Object.entries(palettes).map(([key,label]) =>
        `<button type="button" data-palette="${key}" aria-pressed="${selected === key}"><span>${I("Check")}</span>${label}</button>`).join("")}</div>
      <small>仅在此浏览器生效</small></div>`;
  }
  function chooseColor(event) {
    const choice = event.target.closest("button[data-palette]");
    if (!choice) return;
    usePalette(choice.dataset.palette);
    for (const button of event.currentTarget.querySelectorAll("button"))
      button.setAttribute("aria-pressed", String(button === choice));
    try { localStorage.setItem("eternityx.appearance", choice.dataset.palette); }
    catch { event.currentTarget.querySelector("small").textContent = "仅本次打开有效"; }
  }

  function graphLink() {
    return `<button class="md-orbit" data-cmd="route map" aria-label="打开记忆图谱">
      <svg aria-hidden="true" viewBox="0 0 210 106" fill="none" stroke="currentColor">
        <g transform="rotate(-15 105 53)">
          <path d="M105 53C40 -16 6 102 61 86S155 -17 179 37 123 78 105 53Z" stroke-width="2.4"/>
          <ellipse cx="105" cy="54" rx="98" ry="26" opacity=".45" transform="rotate(30 105 54)"/>
          <ellipse cx="105" cy="54" rx="86" ry="37" opacity=".35" transform="rotate(-9 105 54)"/>
          <g fill="currentColor" stroke="none"><circle cx="61" cy="86" r="5"/><circle cx="179" cy="37" r="4"/>
            <path d="M105 31Q107 51 127 53Q107 55 105 75Q103 55 83 53Q103 51 105 31Z"/></g>
        </g><path d="M46 8v16m-8-8h16M178 73v12m-6-6h12" stroke-width="2" stroke-linecap="round"/>
      </svg><span>${I("Waypoints")}记忆图谱${I("ArrowRight")}</span></button>`;
  }
  function chrome() {
    if (!$("#shell")) return;
    paint();
    const [id, sectionTitle] = entry(current);
    const label = Object.hasOwn(activityTitles, current) ? activityTitles[current] : sectionTitle;
    const parent = parentOf(id);
    const activity = parent === "desk" && current !== "desk";
    const back = activity ? "desk" : spacePages.includes(current) ? "spaces" :
      current === "policy" ? "advanced" : current === "exports" ? "account" : "";
    const backTitle = {desk:"全部活动", spaces:"空间与权限", advanced:"高级设置", account:"账户与外观"};
    const header = $("#shell > header"), rail = $("#rail"), quick = $("#mdNav");
    // Keep the brand SVG, navigation and focus alive across renders.
    const headerKey = JSON.stringify([back, id === "images", current === "home", store.project, !!store.sharedOnly]);
    if (header.viewKey !== headerKey) {
      header.viewKey = headerKey;
      header.innerHTML =
        `<button id="openMenu" class="icon" aria-label="打开导航" aria-controls="rail" data-cmd="menu">${I("Menu")}</button>
        <button class="crumb-project" data-cmd="spacesDialog" title="切换项目与管理成员">${I("Folder")}<span class="truncate">${esc(store.project)}</span></button>
        ${back ? `<button type="button" class="ws-return" data-cmd="route ${back}">${backTitle[back]}</button>` : ""}
        ${id === "images" ? '<button type="button" class="ws-return" data-cmd="route library">资料库</button>' : ""}
        <span class="ws-label"><span aria-hidden="true">/</span>${label}</span><div class="fill"></div>
        ${current === "home" ? "" : `<button class="ws-search" data-cmd="searchDialog" aria-label="检索记忆 ⌘K">${I("Search")}<span>搜索记忆</span><kbd>⌘ K</kbd></button>`}
        ${paletteMenu()}
        <button class="primary new" aria-label="新增记忆" data-cmd="edit">${I("Plus")}<span>新增记忆</span></button>`;
      $("#mdPalette").onclick = chooseColor;
      if (!("showPopover" in HTMLElement.prototype)) {
        $("#mdColor").hidden = true;
        $("#mdPalette").hidden = true;
      }
    }
    const resume = current !== "guide" && !store.sharedOnly && store.guide?.state === "active";
    let guide = header.querySelector(".guide-return");
    if (resume && !guide) {
      guide = document.createElement("button");
      guide.type = "button";
      guide.className = "guide-return";
      guide.dataset.cmd = "route guide";
      header.querySelector(".fill").after(guide);
    }
    if (resume) guide.textContent = "继续引导 " + store.guide.step + "/7";
    else guide?.remove();
    if (header.routeId !== id) {
      header.routeId = id;
      document.title = (window.eternityxSettings.category(current) || label) + " · EternityX Studio";
      header.querySelector(".ws-label").lastChild.textContent = label;
    }
    const identity = JSON.stringify([store.user, store.project, !!store.sharedOnly]);
    if (rail.viewKey !== identity) {
      rail.viewKey = identity;
      rail.destination = null;
      rail.innerHTML = `<div class="ws-brand">${brand}${btn("X", "关闭导航", "menu")}</div>
        <nav aria-label="工作空间">${destinations(parent)}</nav>
        ${store.sharedOnly ? "" : destinations(parent, ["desk"])}
        <button class="ws-user" aria-label="设置" data-cmd="route settings" ${parent === "settings" ? 'aria-current="page"' : ""}>
          ${I("Settings2")}设置<span class="truncate">${esc(store.user)}</span></button>`;
      quick.innerHTML = destinations(parent);
    }
    if (rail.destination !== parent || rail.memoryRoute !== lastView) {
      rail.destination = parent;
      rail.memoryRoute = lastView;
      for (const nav of [rail, quick]) {
        const active = nav.querySelector(parent === "settings" ? ".ws-user" : ".dest-" + parent);
        const old = nav.querySelector("[aria-current]");
        if (old !== active) {
          old?.removeAttribute("aria-current");
          active?.setAttribute("aria-current", "page");
        }
        const memoryButton = nav.querySelector(".dest-list");
        if (memoryButton) memoryButton.dataset.cmd = "route " + lastView;
      }
    }
    menu(false);
  }
  function select(key) {
    ++navigation;
    if (!entry(key)) return;
    if (key !== "home") clearTimeout(timer);
    if (["list", "map", "atlas"].includes(key)) lastView = key;
    if (["graph", "life"].includes(key)) lastView = "atlas";
    if (current !== key) {
      privacyDetail = current === "privacy" && ["access", "share", "projects"].includes(key) ? key : "";
      current = key;
      $("#mdPalette")?.hidePopover?.();
      if (location.hash !== "#" + key) {
        if (history.state?.studioLayer || (location.hash === "#guide" && store.guide?.state !== "active"))
          history.replaceState(null, "", "#" + key);
        else history.pushState(null, "", "#" + key);
      }
    }
    chrome();
  }
  function mount(key, title, body, wide = false) {
    branches.leave();
    // Search refreshes Studio state while its results dialog is still open.
    if (modal.open && !(key === current && $("#lookup"))) modal.close();
    opened = false;
    $("#memory").hidden = true;
    $("#memory").replaceChildren();
    select(key);
    const host = page();
    host.hidden = false;
    host.dataset.route = key;
    const category = window.eternityxSettings.category(key);
    host.setAttribute("aria-label", category || title);
    if (category) window.eternityxSettings.mount(host, key, body);
    else host.innerHTML = wide
      ? body
      : `<div class="ws-content"><div class="split ws-title"><h2>${esc(title)}</h2></div>${body}<p class="err" role="alert"></p></div>`;
    host.scrollTop = 0;
    if (!host.querySelector("#settingsNav [aria-current]:focus")) host.focus({ preventScroll: true });
  }
  function showMemory() {
    previousMemory = memory[view];
    select(previousMemory);
    page().replaceChildren();
    page().hidden = true;
    $("#memory").hidden = false;
  }
  function navigate(key, guideStep) {
    ++navigation;
    if (!store || !entry(key)) return;
    if (modal.open) modal.close();
    if (memory.includes(key)) return viewAs(memory.indexOf(key));
    if (key === "home") return dashboard();
    if (key === "reviews") return reviewInbox();
    if (key === "batches") return window.eternityxDesk(key, {group: $(".au-effect")?.dataset.returnGroup});
    if (key === "library") return libraryDialog($("#images")?.libraryState?.());
    if (key === "images") return window.eternityxImages();
    if (key === "projects") return dossierDialog();
    if (key === "clients") return clients();
    if (key === "guide") return !store.guideAllowed || store.sharedOnly ? dashboard() : window.eternityxGuide(guideStep);
    if (key === "spaces") return window.eternityxSettings.spaces();
    if (key === "account") return window.eternityxSettings.account();
    if (key === "curator") return openCurator();
    const section = Object.keys(consoleRoutes).find(
      (k) => consoleRoutes[k] === key,
    );
    if (section) return window.agentConsole("", section);
    return window.eternityxDesk(key === "desk" ? "home" : key);
  }
  function escape() {
    if ("showPopover" in HTMLElement.prototype && $("#mdPalette")?.matches(":popover-open")) return;
    if ($("#shell")?.classList.contains("expanded")) menu(false);
    else if (current === "guide") document.querySelector("#firstRun [data-guide=later]")?.click();
    else if (opened || lookupDetail()) dismiss();
    else if (current === "private" || (privacyDetail && current === privacyDetail)) navigate("privacy");
    else if (spacePages.includes(current)) navigate("spaces");
    else if (current === "policy") navigate("advanced");
    else if (current === "assistant") navigate("chat");
    else if (current === "images") { if (!$("#images")?.backOne?.()) navigate(parentOf(current)); }
    else if (current && current !== "desk" && parentOf(entry(current)[0]) === "desk") navigate("desk");
    else if (current && current !== "home" && !memory.includes(current))
      navigate(previousMemory || "home");
  }
  function update(preserveMap = false) {
    if (preserveMap && current === memory[0] && $("#memory .heading")) {
      chrome();
      $("#memory .heading").outerHTML = heading();
      return;
    }
    if (current === "home") dashboard(true);
    else if (memory.includes(current)) render(true);
    else chrome();
  }
  // Match exact revisions only. Never attribute a later manual edit to a
  // previous learning event, or offer its undo action on the newer version.
  function recentChanges(items = []) {
    const states = { added: "新增", updated: "更新", merged: "合并", restored: "恢复", retired: "停用", undone: "撤销" };
    const events = new Map();
    for (const item of items) {
      if (/^[a-f0-9]{32}$/.test(item.id) && item.note && Object.hasOwn(states, item.status) &&
          Number.isSafeInteger(item.revision) && !events.has(item.note)) events.set(item.note, item);
    }
    const rows = [];
    for (const note of store.notes) {
      const event = events.get(note.id);
      const match = event && note.owner === store.user && note.scope === "private" && event.revision === note.revision;
      if (event && event.revision > note.revision) continue;
      if (event) events.delete(note.id);
      if (note.status === "active" || match) {
        rows.push({ note, event: match ? event : null, updated: note.updated });
      }
    }
    // Polling may see an applied revision before the next Studio refresh.
    for (const event of events.values()) {
      const updated = event.updated || event.occurred_at;
      if (Number.isFinite(Date.parse(updated))) rows.push({ event, updated });
    }
    return rows.sort((a, b) => b.updated.localeCompare(a.updated)).slice(0, 5).map(({ note, event, updated }) => {
      const item = note || event;
      const learning = event && "learning all " + event.id;
      const open = note?.status === "active" ? "openRecent " + note.id : learning;
      const names = window.eternityxDevices;
      const source = event ? ["学习记录 · " + states[event.status], names.computer(event),
        names.program(event) || event.client, names.agent(event)] : [note.client];
      const cue = note?.kind === "decision" ? [decisionDate(note), decisionEvidence(note) || note.record?.evidence] : [];
      const info = [...cue, kinds[item.kind], ...source, scopeName(item)].filter(Boolean).join(" · ");
      const inspect = event?.can_undo ? "查看与撤销" : event?.can_restore ? "查看与恢复" : "学习详情";
      return `<div class="ws-change">
        <button data-cmd="${esc(open)}">${ico(kindsIcon[item.kind] || "FileText", visualKey(item))}
          <span class="truncate">${esc(item.title || "未命名记忆")}<small title="${esc(info)}">${esc(info)}</small></span>
          <time>${fmt(updated)}</time>
        </button>
        ${event && (open !== learning || event.can_undo || event.can_restore) ? action(inspect, learning, "", "action") : ""}
      </div>`;
    }).join("") || empty("还没有生效的记忆", "写下第一条事实、偏好或决定。", action("新增记忆", "edit", "Plus", "action"));
  }
  async function projectPanel() {
    const root = $("#wsProjects"), snapshot=store;
    if (!root) return;
    const live=()=>root.isConnected && snapshot===store;
    try {
      const prepared = await branches.homeProjects();
      if (!live()) return;
      const data = prepared || await discoverySnapshot();
      if (!live()) return;
      const {journeys,suggestions,proposals}=projectOptions(data);
      const total=projectTotal(journeys);
      $("#wsProjectCount").textContent=total.toLocaleString("zh-CN");
      const lead=suggestions[0] || proposals[0] || journeys[0];
      const listed=[...proposals,...journeys].filter(p=>p!==lead).slice(0,3);
      const hint=p=>p.children?"Astra 推断 · "+p.children.length+" 个子项目":p.automatic?"Astra 自动建档":p.pending?"候选项目":p.rows.some(r=>r.n.record)?"已建档":"自动关联";
      root.innerHTML=`<div class="split"><h2>项目演化</h2>${action("全部项目","route projects","ArrowRight","action")}</div>
        ${dailyProjectStatus(data.auto_status)}
        ${lead ? `<div class="ws-lead">
          <small>${lead.children || lead.automatic ? hint(lead) :lead.pending?"建议关联":suggestions.length?"建议建档":"最近更新"} · ${lead.rows.length} 条依据</small>
          <h3 class="truncate">${esc(journeyName(lead))}</h3>
          <p class="truncate">${esc(lead.rows.at(-1).n.title)}</p>
          ${lead.rows.length>1?`<p class="truncate">→ ${esc(lead.rows[0].n.title)}</p>`:""}
          ${data.auto_status ? '<button class="primary" data-follow="0">查看项目演化</button>' : `<button class="primary" data-build="0">${lead.pending?"预览关联建议":"生成演化"}</button>
          ${!lead.pending?'<button data-follow="0">查看时间线</button>':""}`}</div>
          ${listed.map((p,i)=>`<button class="ws-follow" data-${p.pending?"build":"follow"}="${i+1}">
            <span class="truncate">${esc(journeyName(p))}</span><small>${hint(p)} · ${p.rows.length} 条</small>${I("ChevronRight")}</button>`).join("")}`
        : data.auto_status ? `<p class="description">找到有共同目标的独立依据后，Astra 会自动建档。</p>`
        : `<p class="description">${!data.enabled?"开启项目发现后，可以按私人记忆中的项目线索生成建议。":data.pending?"正在分析 "+Number(data.pending)+" 条记忆。":"暂无可合并的依据。先添加一条带项目名称的记录。"}</p>
           ${data.enabled ? action("新建项目记录","newMilestone","Plus","action") : action("配置项目发现","route projects","ArrowRight","action")}`}`;
      const visible=[lead,...listed];
      root.onclick=async e=>{
        const b=e.target.closest("button");
        if (!b || !live()) return;
        if (b.hasAttribute("data-build")) {
          // The graph is display-only. Open the editor with a freshly
          // authorized project version and reselect by project and branch.
          const ready = () => live() && b.isConnected && !modal.open;
          if (b.disabled || !ready()) return;
          b.disabled = true;
          try {
            const fresh = await api("studio/discovery", {op:"overview"}, "POST", ready);
            if (ready()) evolutionPreview(discoveryView(fresh), visible[b.dataset.build]);
          } catch {
            if (ready()) notice("未能核对最新项目依据，请重试。");
          } finally {
            if (b.isConnected) b.disabled = false;
          }
          return;
        }
        if (b.hasAttribute("data-follow")) {
          const p=visible[b.dataset.follow];
          dossierDialog({topic:p.name,branch:p.branch,journey:p.key});
        }
      };
    } catch {
      if (live()) {
        $("#wsProjectCount").textContent="—";
        root.innerHTML='<h2>项目演化</h2><p class="description">暂时无法读取项目依据。</p>'+action("打开项目页","route projects","FolderOpen","action");
      }
    }
  }
  function dashboard(keep = false) {
    const y = keep ? page().scrollTop : 0;
    const expanded = keep && $("#wsDetails")?.open;
    const notes = store.notes.filter((n) => n.status === "active");
    const drafts = store.notes.filter((n) => n.owner === store.user && n.scope === "private" && n.status === "draft");
    const newest = !store.decisions?.delegated && drafts.reduce((last, n) =>
      !last || n.updated > last.updated ? n : last, null);
    const shared = notes.filter((n) => n.scope === "shared").length;
    const counts = Object.entries(kinds).map(([kind, name]) => [
      kind,
      name,
      notes.filter((n) => n.kind === kind).length,
    ]);
    const num = (n) => n.toLocaleString("zh-CN");
    const stat = (key, name, total, icon, detail) =>
      `<button data-cmd="${key}" class="ws-stat"><span>${I(icon)}${name}</span><strong>${num(total)}</strong><small>${detail}</small></button>`;
    const colors = [
      "var(--s)",
      "var(--d)",
      "var(--c)",
      "var(--p)",
      "#e5819b",
      "#96ad56",
    ];
    let offset = 0;
    const ring = counts
      .map(([, name, n], i) => {
        const ratio = (n * 100) / (notes.length || 1),
          start = offset;
        offset += ratio;
        return n
          ? `<circle pathLength="100" cx="60" cy="60" r="49" stroke="${colors[i]}" stroke-dasharray="${Math.max(0.1, ratio - (ratio < 100 ? 0.7 : 0))} 100" stroke-dashoffset="${-start}"/>`
          : "";
      })
      .join("");
    mount(
      "home",
      "首页",
      `<div class="ws-home">
      <div class="md-hero"><div class="md-lookup"><div class="ws-welcome"><h1>记忆空间</h1><div class="fill"></div>
        ${btn("RotateCcw", "刷新", "reloadData")}</div>
      <form id="wsLookup" role="search">
        ${I("Search")}<input type="search" placeholder="搜索记忆或提问" aria-label="搜索记忆或输入问题" autocomplete="off" maxlength="2000">
        <button type="submit" value="search" class="primary">搜索</button>
        <button type="submit" value="ask">${I("MessageSquareText")}问记忆</button>
      </form>
      </div>${graphLink()}</div>
      <div id="wsMode" role="status">正在读取后台状态…</div>
      ${newest ? `<div class="ws-inbox pending">${I("Inbox")}
        <div><h2>${num(drafts.length)} 条草稿待审核</h2><p class="truncate">${esc(newest.title || "未命名草稿")}</p></div>
        ${action("开始审核", "route reviews", "ArrowRight", "action")}</div>` : ""}
      <div class="ws-pulse">
        <button data-cmd="toStatus active">${I("Layers")}生效记忆<b>${num(notes.length)}</b></button>
        <button data-cmd="route projects">${I("FolderOpen")}跟踪项目<b id="wsProjectCount">—</b></button>
        <button data-cmd="route clients">${I("Monitor")}采集连接<b id="wsCaptureCount">—</b></button>
        <button data-cmd="route jobs">${I("Clock3")}后台任务<b id="wsTasks">—</b></button>
      </div>
      <div class="ws-monitor">
      <section id="wsProjects" aria-label="项目演化"><h2>项目演化</h2><small>正在核对当前空间的项目依据…</small></section>
      <section class="ws-recent" aria-label="最近变化">
        <div class="split"><h2>最近变化</h2>${action("全部活动", "route desk", "ArrowRight", "action")}</div>
        <div id="wsChanges">${recentChanges()}</div>
      </section></div>
      <details id="wsDetails"><summary>整理进展与统计</summary>
      <div id="wsAutomation" aria-label="学习与整理进展">正在核对授权和学习记录…</div>
      <div class="ws-stats">
        ${stat("toStatus active", "生效记忆", notes.length, "Layers", num(shared) + " 条项目共享")}
        ${stat("toStatus draft", "私人草稿", drafts.length, "Inbox", "在记忆列表中查看")}
        ${stat("route library", "资料库", archiveTotal(), "Files", "按主题与子类浏览")}
        ${stat("route clients", "已授权凭证", store.clients.length, "Cable", "查看客户端权限")}
      </div>
      <div class="ws-grid"><section class="ws-kinds"><div class="split"><h2>记忆分布</h2>${action("查看图谱", "route map", "Waypoints", "action")}</div>
        <div class="ws-distribution"><div class="ws-ring"><svg aria-hidden="true" viewBox="0 0 120 120" stroke-width="14" fill="none"><circle cx="60" cy="60" r="49" stroke="var(--line)"/>${ring}</svg><strong>${num(notes.length)}</strong></div>
        <div>${counts.map(([kind, name, n], i) => `<button data-cmd="openCategory ${kind}" ${n ? "" : "disabled"}><i style="background:${colors[i]}"></i>${name}<b>${num(n)}</b></button>`).join("")}</div></div>
      </section><section class="ws-running"><div class="split"><h2>服务状态</h2>${action("后台整理", "route desk", "ArrowRight", "action")}</div><div id="wsService" role="status">正在读取…</div></section></div></details></div>`,
      true,
    );
    $("#wsDetails").open = !!expanded;
    $("#wsLookup").onsubmit = e => {
      e.preventDefault();
      const query = e.currentTarget.querySelector("input").value.trim();
      if (e.submitter?.value === "ask") openMemoryQuestion(query);
      else searchDialog(query);
    };
    page().scrollTop = y;
    pollService();
  }
  // Keep the learning and project links in the same live region as the
  // existing controls. Move them first in the DOM for keyboard users too.
  function arrangeOverview(section) {
    const columns = section.querySelector(".au-columns");
    if (!columns) return;
    section.prepend(columns);
    const progress = columns.querySelector(".au-lines");
    if (progress) {
      const project = progress.querySelector('[data-cmd^="projectChange "], [data-cmd="route projects"]');
      const pending = progress.querySelector('[data-cmd="learning pending"]');
      if (pending) {
        pending.querySelector("span").textContent = store.decisions?.delegated ? "Astra 学习队列" : "学习待审";
        progress.prepend(pending);
      }
      if (project) progress.prepend(project);
      const heading = document.createElement("h2");
      heading.textContent = "项目与整理进展";
      progress.prepend(heading);
    }
  }
  function showOverview(data) {
    const bar = $("#wsMode"), section = $("#wsAutomation"), node = $("#wsService"), changes = $("#wsChanges");
    const { mode, worker, exceptions, suspended, resume_mode: resume } = data;
    const modes = { paused: "后台已暂停", managed: "智能托管", local: "仅本地", legacy: "按单项授权" };
    const count = data.connections.filter(c => c.effective).length;
    $("#wsCaptureCount").textContent=String(count);
    $("#wsTasks").textContent=worker?.running===false ? "已停止" : worker?.pending ? worker.pending+" 项" : worker?.running ? "空闲" : "—";
    const learning = mode === "paused" ? "自动学习已暂停" : !exceptions.capture ? "采集已关闭" :
      count ? count + " 个连接可采集" : "暂无可采集连接";
    const grants = data.providers.filter(p => p.authorized).length;
    const cloud = mode === "paused" || mode === "local" ? "后台不外发" :
      mode === "legacy" ? "云端按单项授权" : grants ? "托管已授权 " + grants + " 个模型" : "托管模型未授权";
    const canSuspend = /^[a-f0-9]{64}$/.test(data.settings_version) && (mode === "paused"
      ? suspended === true && ["legacy", "managed", "local"].includes(resume)
      : suspended === false);
    if (!bar.contains(document.activeElement) || bar.querySelector(":disabled")) {
      bar.innerHTML = `${action(modes[mode], "route settings", "SlidersHorizontal")}
        ${action(learning, exceptions.capture ? "route clients" : "route settings")}
        ${action(store.decisions?.delegated ? "私人草稿自动审核" : "私人草稿与审核", "route reviews", "Inbox")}
        ${action("共享范围", "route privacy")}${action(cloud, "route privacy", "ShieldCheck")}
        ${!data.connections.length ? action("添加设备", "route clients", "Plus", "action") : ""}
        ${canSuspend ? `<button data-setting="suspend">${suspended ? "恢复后台" : "暂停后台"}</button>` : ""}`;
      const toggle = bar.querySelector("[data-setting]");
      if (toggle) toggle.onclick = async () => {
        const live = () => toggle.isConnected && current === "home";
        ++homeRequest;
        clearTimeout(timer);
        toggle.disabled = true;
        try {
          const result = await window.eternityxAutomation.changeSetting(data, toggle, live);
          if (!live() || !result) return;
          notice(result.message);
          if (result.data) showOverview(result.data);
          else overviewFailure(result.message);
        } catch {
          if (live()) overviewFailure("无法确认后台状态，请刷新核对。");
        } finally {
          toggle.disabled = false;
          if (bar.isConnected) timer = setTimeout(pollService, 60000);
        }
      };
    }
    if (!changes.contains(document.activeElement)) changes.innerHTML = recentChanges(data.learning.items);
    const details = $("#wsDetails");
    const full = value => {
      details.ontoggle = null;
      section.innerHTML = window.eternityxAutomation.home(value);
      arrangeOverview(section);
      const catalog = window.eternityxAutomation.bindCatalog(section, value);
      window.eternityxAutomation.bindCurator(section, catalog);
    };
    if (!section.contains(document.activeElement) && !section.querySelector("details[open],.au-catalog[aria-busy]")) {
      if (data.catalog !== null || data.curator !== null) full(data);
      else {
        const request = homeRequest;
        const live = () => section.isConnected && request === homeRequest && current === "home";
        let loading = false;
        section.textContent = "正在核对整理明细…";
        details.ontoggle = async () => {
          if (!details.open || !live() || loading) return;
          loading = true;
          try {
            const next = await window.eternityxAutomation.read(live);
            if (live()) full(next);
          } catch (error) {
            if (live()) section.textContent = window.eternityxAutomation.failure(error);
          } finally {
            loading = false;
          }
        };
        if (details.open) details.ontoggle();
      }
    }
    if (node.contains(document.activeElement)) return;
    const auto = exceptions.patrol;
    const patrol = mode === "paused" ? "全局暂停" : typeof auto !== "boolean" ? "未知" :
      !auto ? "已关闭" : worker?.running === false ? "待服务启动" : "已开启";
    node.innerHTML = `<button data-cmd="route jobs"><span><i class="${worker?.running === true ? "running" : ""}"></i>任务服务</span><b>${typeof worker?.running !== "boolean" ? "未知" : worker.running ? "运行中" : "已停止"}</b></button>
      <button data-cmd="route jobs">待处理 Agent 任务<b>${esc(worker?.pending ?? "未知")}</b></button>
      <button data-cmd="route access">本地自动巡检<b>${patrol}</b></button>`;
  }
  function overviewFailure(message) {
    $("#wsMode").innerHTML = esc(message) + action("重试", "route home", "RotateCcw", "action");
    $("#wsCaptureCount").textContent=$("#wsTasks").textContent="—";
    $("#wsService").innerHTML = "状态暂不可用 " + action("查看任务", "route jobs", "ArrowRight", "action");
    $("#wsAutomation").textContent = message;
    $("#wsChanges").innerHTML = recentChanges();
  }
  let timer;
  async function pollService() {
    clearTimeout(timer);
    if (current !== "home" || document.hidden) return;
    const node = $("#wsService"), automation = window.eternityxAutomation;
    if (!node || $("#wsMode [data-setting]:disabled")) return;
    projectPanel();
    if (!automation) return overviewFailure("后台整理组件未载入，请重新加载页面。");
    const request = ++homeRequest;
    const live = () => request === homeRequest && node.isConnected;
    try {
      const data = await automation.read(live, !$("#wsDetails").open);
      if (live()) showOverview(data);
    } catch (error) {
      if (live()) overviewFailure(automation.failure(error));
    } finally {
      if (live()) timer = setTimeout(pollService, 60000);
    }
  }
  document.addEventListener("visibilitychange", pollService);
  async function clientDetails(list) {
    const live = () => list.isConnected;
    const read = (endpoint) =>
      api("studio/" + endpoint, { op: "overview" }, "POST", live);
    const [plans, access] = await Promise.allSettled([
      read("agent"),
      read("caretaker"),
    ]);
    if (!live()) return;
    const settings = access.value?.automation;
    const types = {
      incremental: "增量提炼",
      projects: "项目进展",
      deep: "深度复查",
      weekly: "偏好与关系",
    };
    const modes = {
      local: "本地",
      progressive: "逐级分析",
      flash: "Flash",
      astra: "Astra",
    };
    for (const row of list.querySelectorAll("[data-credential]")) {
      const key = row.dataset.credential;
      const grant = access.value?.clients?.find((c) => c.id === key);
      const permission = !grant
        ? "咨询权限未知"
        : !grant.enabled
          ? "未授权咨询"
          : settings?.cloud === true
            ? "已授权咨询"
            : settings?.cloud === false
              ? "已授权咨询 · 空间未开启"
              : "已授权咨询 · 空间状态未知";
      const assigned = plans.value?.plans?.filter((p) => p.client === key);
      const details = !assigned
        ? ["计划状态未知"]
        : assigned.length
          ? assigned.map((p) =>
              [
                types[p.kind] || "后台任务",
                p.authorized === true
                  ? modes[p.mode] || "模式未知"
                  : "授权已失效",
                "每 " + p.minutes + " 分钟",
                "待处理 " + p.pending + " 条",
              ].join(" · "),
            )
          : ["未设置后台计划"];
      row.replaceChildren(
        ...[permission, ...details].map((text) => {
          const label = document.createElement("small");
          label.textContent = text;
          return label;
        }),
      );
    }
  }
  return {
    clientDetails,
    palettes, usePalette,
    prepare,
    init,
    initial,
    navigate,
    select,
    mount,
    showMemory,
    update,
    reset,
    menu,
    escape,
    chrome,
    deskTabs,
    deskRoute,
    consoleRoutes,
    get current() {
      return current;
    },
    get memory() {
      return memory.includes(current);
    },
  };
})();
