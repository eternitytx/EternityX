"use strict";
// The server persists only the checkpoint. Never retain answers, model keys or pairing secrets.
window.eternityxGuide = function (request) {
  if (!store || !token || !store.guideAllowed || store.sharedOnly) return;
  const steps = [
    ["welcome","欢迎","Orbit","欢迎使用 <span>EternityX Memory</span>","让常用的 AI 助手记住你的偏好和项目决定。你可以先在本机使用，之后再连接 Agent。"],
    ["identity","身份","Fingerprint","确认你的记忆空间","这是当前已验证的身份。私人记忆只归这个账号，项目共享需要单独授权。"],
    ["appearance","外观","Shapes","选一个喜欢的样子","布局和明暗模式跟随账号，主题色保存在当前浏览器。"],
    ["models","模型","BrainCircuit","选择 AI 的工作方式","本地向量检索已经可以使用。需要语义审核或更复杂的判断时，再连接模型。"],
    ["policy","记忆策略","ShieldCheck","决定什么可以记住","召回、采集和共享分别控制。继续或跳过本页都不会新增授权。"],
    ["agent","连接","Cable","连接你的 Agent","在目标设备的项目目录中操作。每个客户端单独配对，配对码只填在受信任的配对界面。"],
    ["memory","体验","Sparkles","试试第一条记忆","写下一条愿意保存的偏好，然后搜索它。也可以直接进入工作区。"],
  ];
  const {project,user} = store, session = token;
  let checkpoint = store.guide || {revision:0}, busy = false, agent = "codex";
  const wanted = steps.findIndex(item => item[0] === request);
  let step = wanted >= 0 ? wanted+1 : ["active","later"].includes(checkpoint.state) ? checkpoint.step : 1;
  workspace.mount("guide", "使用引导", '<section id="firstRun" aria-label="EternityX Memory 使用引导"></section>', true);
  const root = $("#firstRun");
  const live = () => root.isConnected && workspace.current === "guide" && token === session &&
    store?.project === project && store.user === user && store.guideAllowed && !store.sharedOnly;
  const find = s => root.querySelector(s);
  const button = (key, title, icon="", style="") => `<button type="button" class="${style}" data-guide="${key}">${icon ? I(icon) : ""}${title}</button>`;
  const link = (key,title,detail,icon) => `<button type="button" class="fg-link" data-guide="${key}">
    ${I(icon)}<span><strong>${title}</strong><small>${esc(detail)}</small></span>${I("ChevronRight")}</button>`;
  const info = (title, value) => `<div class="fg-line"><span>${title}</span><strong>${esc(value)}</strong></div>`;
  function message(text) {
    if (live()) find(".fg-alert").textContent = text;
  }
  const follow = {
    account:"account", spaces:"spaces", models:"sota", billing:"limits", policy:"writing",
    retrieval:"retrieval", clients:"clients", ask:"chat",
  };
  async function save(next, state="active") {
    if (checkpoint.step === next && checkpoint.state === state) return true;
    const result = await api("studio/guide", {step:next,state,revision:checkpoint.revision}, "POST", live);
    if (!live()) return false;
    if (result?.step !== next || result.state !== state || result.revision !== checkpoint.revision+1)
      throw Error("进度尚未确认，请刷新后继续。");
    checkpoint = store.guide = result;
    return true;
  }
  function agentDetail() {
    if (agent === "mcp") return `<div class="fg-connect"><ol>
      <li>在设备页为客户端创建独立凭证。建议先只读共享记忆，按需再开放私人读取或写入。</li>
      <li>远程 MCP 使用服务的 HTTPS 地址加 <code>/mcp</code>。把凭证存入客户端的安全设置。</li>
      <li>本地 stdio 可使用下方命令。先将 ETXM_CONFIG 指向已有的私有配置文件。仅接入 MCP 不会安装自动采集钩子。</li>
      </ol><div class="fg-cli"><code>etxm mcp --config "$ETXM_CONFIG"</code>${button("copy","复制命令")}</div></div>`;
    const codex = agent === "codex";
    const command = codex ? "etxm setup --agent codex" : 'hermes etxm pair --workspace "$PWD"';
    return `<div class="fg-connect"><ol>
      <li>${codex ? '在 Codex 从 GitHub 添加 <code>eternitytx/EternityX</code>，安装 EternityX Memory Sync。' :
        '在支持 SDK 的新 Hermes 配置中安装并启用插件，使用可达的公网 HTTPS 服务。已有原生接入请保持原配置。'}</li>
      <li>打开设备页，点「配对 Agent」。在客户端输入地址和一次性配对码，10 分钟内回 EternityX Memory 核对设备和六位确认码。</li>
      <li>${codex ? '在 /hooks 中检查并信任需要的钩子，打开新对话验证召回。' : '运行 hermes etxm status 检查连接，新会话中验证召回。'}</li>
      </ol><div class="fg-cli"><code>${command}</code>${button("copy","复制命令")}</div>
      <small>${codex ? '在已安装 etxm 的终端运行，或在插件里说「连接我的 EternityX Memory」。' : '命令在要接入的项目目录执行。'}</small></div>`;
  }
  function body() {
    switch(step) {
      case 1: return `<div class="fg-intro">${I("ShieldCheck")}<span>设置可稍后继续。授权始终由你确认。</span></div>`;
      case 2: return info("账号",user) + info("当前空间",project) +
        link("spaces","项目与成员","切换空间、管理成员和共享范围","Users") +
        (store.can_open_login || store.personal_login ? link("account",store.can_open_login?"开通个人登录":"修改个人口令","通过账号页完成身份验证","KeyRound") :
          '<p>沿用当前登录方式，无需另设口令。</p>');
      case 3: return `<form class="fg-visual">
        <fieldset><legend>布局</legend>${choices("theme", styles, theme)}</fieldset>
        <fieldset><legend>外观</legend>${choices("mode", modes, mode)}</fieldset>
        <fieldset><legend>主题色</legend><div class="fg-colors">${Object.entries(workspace.palettes).map(([k,v]) =>
          `<label><input type="radio" name="palette" value="${k}" ${document.documentElement.dataset.palette===k?"checked":""}>
          <span data-palette="${k}">${I("Check")}</span>${v}</label>`).join("")}</div></fieldset>
        </form>`;
      case 4: return info("本地检索",store.model || "未提供模型名") +
        '<p class="fg-status" role="status">正在核对已绑定的模型…</p>' +
        link("models","模型与审核","检查本地模型、连接 API 或设置模型角色","BrainCircuit") +
        link("billing","用量与预算","设置调用限额与费用","SlidersHorizontal");
      case 5: return '<p class="fg-status" role="status">正在核对授权…</p>' +
        link("retrieval","自动召回","选择检索方式，按 Agent 的访问权限返回相关记忆","Search") +
        link("policy","自动记忆","管理采集和入库规则，客户端还需单独同意","Inbox") +
        link("spaces","共享与访问","查看项目成员、共享副本及客户端授权","Users");
      case 6: return `<div class="fg-switch" role="group" aria-label="选择客户端">
          ${button("codex","Codex")}${button("hermes","Hermes")}${button("mcp","MCP / CLI")}</div>
          <div class="fg-agent">${agentDetail()}</div>${link("clients","打开设备与密钥","配对 Agent 或检查已有连接","Cable")}`;
      case 7: return info("生效记忆",store.notes.filter(n=>n.status==="active").length+" 条") +
        link("write","新增私人记忆","例如「每周五下午复盘项目」","Plus") +
        link("search","检索已保存的内容","试着搜索「什么时候复盘项目」","Search") +
        link("ask","问记忆","根据已授权的内容提问","MessageSquareText");
    }
  }
  function markAgent() {
    for (const b of root.querySelectorAll(".fg-switch button")) b.setAttribute("aria-pressed",String(b.dataset.guide===agent));
  }
  async function summary() {
    const slot = find(".fg-status");
    if (!slot) return;
    const current = () => live() && slot.isConnected;
    try {
      if (step===4) {
        const data = await window.eternityxAutomation.read(current);
        if (!current()) return;
        const names = [data.lan?.model, ...data.providers.filter(p=>p.configured && p.authorized && p.available !== false).map(p=>p.model)].filter(Boolean);
        slot.textContent = names.length ? "可用模型 · " + [...new Set(names)].join("、") : "可先使用本地检索，稍后再配置模型。";
      } else {
        const [learning,auto] = await Promise.all([
          api("studio/learning",{op:"overview",limit:1},"POST",current),
          window.eternityxAutomation.read(current,true),
        ]);
        if (!current()) return;
        slot.textContent = "空间采集 · " + (auto.suspended || auto.mode==="paused" ? "后台已暂停" :
          learning.enabled === true ? "已开启" : learning.enabled === false ? "已关闭" : "状态未知");
      }
    } catch {
      if (current()) slot.textContent = "暂时无法核对，请在配置页查看。";
    }
  }
  function render() {
    const [key,label,icon,title,detail] = steps[step-1];
    const last = step === steps.length;
    root.dataset.step = key;
    root.innerHTML = `<div class="fg-wrap">
      <div class="fg-top">${brand}<div>${button("later","稍后继续")}${!last?button("exit","跳过引导"):""}</div></div>
      <div class="fg-stage">
        <div class="fg-poster" aria-hidden="true">
          <div class="fg-orbit"><i></i><i></i><i></i><strong>${I(icon)}</strong></div>
          <div class="fg-sequence">${steps.map(([,part],i)=>`<span class="${i===step-1?"current":""}">${part}</span>`).join("")}</div>
        </div>
        <div class="fg-main">
          <div class="fg-meter"><span>第 ${step} 步，共 7 步</span><progress max="7" value="${step}" aria-label="引导进度"></progress></div>
          <h1 tabindex="-1">${title}</h1><p>${detail}</p>
          <div class="fg-options">${body()}</div><div class="fg-alert" role="status"></div>
          <div class="fg-steps">${step>1?button("back","上一步","ArrowLeft"):""}<div></div>
          ${step>=3 && !last?button("skip","跳过"):""}
          ${button("next",last?"进入工作区":step===1?"开始设置":step===3?"应用并继续":step===2?"确认并继续":"下一步",last?"Check":"ArrowRight","primary")}</div>
        </div>
      </div></div>`;
    markAgent();
    root.parentElement.scrollTop=0;
    find("h1").focus({preventScroll:true});
    summary();
  }
  async function apply() {
    const values = Object.fromEntries(new FormData(find("form")));
    if (!Object.hasOwn(styles,values.theme) || !Object.hasOwn(modes,values.mode) ||
        !Object.hasOwn(workspace.palettes,values.palette)) throw Error("请选择外观。");
    const prefs = {theme:values.theme,mode:values.mode,view:store.prefs.view ?? null};
    await lastPrefs;
    if (!live()) return;
    await api("studio/preferences", prefs, "POST", live);
    if (!live()) return;
    store.prefs = prefs;
    theme = prefs.theme;
    mode = prefs.mode;
    workspace.usePalette(values.palette);
    try { localStorage.setItem("eternityx.appearance",values.palette); } catch { notice("主题色仅在本次会话有效。"); }
    paint();
  }
  root.onchange = e => {
    if (step!==3) return;
    const values = Object.fromEntries(new FormData(find("form")));
    find(".fg-poster").dataset.palette=values.palette;
    find(".fg-poster").dataset.preview=values.mode==="system" ?
      (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : values.mode;
    find(".fg-poster").dataset.layout=values.theme;
  };
  root.onclick = async event => {
    const b = event.target.closest("[data-guide]");
    if (!b || !live() || busy) return;
    const op = b.dataset.guide;
    if (["codex","hermes","mcp"].includes(op)) {
      agent=op;
      markAgent();
      find(".fg-agent").innerHTML=agentDetail();
      return;
    }
    if (op==="copy") {
      try { await navigator.clipboard.writeText(find(".fg-cli code").textContent); message("已复制命令。"); }
      catch { message("请选中命令手动复制。"); }
      return;
    }
    if (op==="exit" && !confirm("结束本次引导？已应用的设置会保留，之后可从设置重新开始。")) return;
    busy=true;
    const options = find(".fg-wrap");
    options.inert = true;
    try {
      const status = op==="later" ? "later" : op==="exit" ? "skipped" : op==="next" && step===7 ? "done" : "active";
      const next = status!=="active" ? step : op==="back" ? step-1 : ["next","skip"].includes(op) ? step+1 : step;
      if (op==="next" && step===3) await apply();
      if (!live() || !await save(next,status)) return;
      if (status!=="active") {
        workspace.navigate("home");
        if (status==="later") notice("已保存进度。可在设置 → 账户与外观中继续。");
        return;
      }
      if (Object.hasOwn(follow,op)) return workspace.navigate(follow[op]);
      if (op==="write") return edit();
      if (op==="search") return searchDialog();
      step=next;
      render();
    } catch (e) {
      if (!live()) return;
      if (["exit","later"].includes(op) || (op==="next" && step===7)) {
        workspace.navigate("home");
        notice("引导进度未保存，下次可能再次显示。");
      } else message(e.message || "未能完成，请重试。");
    } finally {
      busy=false;
      options.inert=false;
    }
  };
  render();
  if (step!==checkpoint.step || checkpoint.state!=="active") {
    busy = true;
    const panel = find(".fg-wrap");
    panel.inert = true;
    save(step).catch(e=>message(e.message)).finally(()=>{ busy=false; panel.inert=false; });
  }
};
