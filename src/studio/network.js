"use strict";

// Build a read-only projection. Never use proximity, similarity or membership
// in the same directory as evidence for a note-to-note relationship.
function networkData(tree, snapshot, discovery, member, label, ready) {
  const nodes = new Map(),
    edges = [],
    seen = new Set();
  const records = new Map(snapshot.items.map((i) => [i.id, i]));
  const dirs = new Map(snapshot.nodes.map((i) => [i.id, i]));
  function add(id, name, type, kind, note) {
    if (!nodes.has(id))
      nodes.set(id, { id, name, type, kind, note, near: new Set(), links: [] });
    return nodes.get(id);
  }
  function link(a, b, kind, text, directed = false) {
    if (!a || !b || a === b) return;
    const key = JSON.stringify([a.id, b.id, kind, text]);
    if (seen.has(key)) return;
    seen.add(key);
    const edge = { a, b, kind, text, directed };
    edges.push(edge);
    a.near.add(b);
    b.near.add(a);
    a.links.push(edge);
    b.links.push(edge);
  }
  for (const [id, leaf] of tree.leaves) {
    const n = leaf.note;
    add(
      id,
      ready || n.scope !== "private"
        ? leaf.name
        : "记忆 · " + n.updated.slice(0, 10),
      "note",
      n.kind,
      n,
    );
    if (n.scope !== "private" || n.owner !== member) continue;
    const meta = records.get(id);
    if (!meta || meta.revision !== n.revision) continue;
    const path = [],
      visited = new Set();
    let key = meta.node;
    while (key) {
      if (!dirs.has(key) || visited.has(key)) {
        path.length = 0;
        break;
      }
      visited.add(key);
      const d = dirs.get(key);
      path.push(d);
      key = d.parent;
    }
    let item = nodes.get(id);
    for (const d of path) {
      const hub = add("d:" + d.id, d.name, "directory", "directory");
      link(hub, item, "folder", "目录归类");
      item = hub;
    }
  }
  for (const [id, peers] of tree.peers) {
    for (const e of peers) {
      if (!e.outgoing) continue;
      const text = label(e);
      link(
        nodes.get(id),
        nodes.get(e.node.note.id),
        e.status === "automatic"
          ? "sota"
          : e.status === "inferred"
            ? "guess"
            : "record",
        text.replace(/^→ /, ""),
        text.startsWith("→"),
      );
    }
  }
  if (discovery) {
    function projectHub(p) {
      const hub = add("p:" + p.key, journeyName(p), "project", "project");
      for (const item of p.ownRows || p.rows)
        link(hub, nodes.get(item.n.id), "project", item.role ? "Astra · " + item.role : item.reason);
      return hub;
    }
    for (const p of projectJourneys(
      discovery.groups,
      discovery.archives,
      nodes,
      discovery.auto_projects,
      discovery.auto_families,
    )) {
      const hub = projectHub(p);
      for (const child of p.children || [])
        link(hub, projectHub(child), "guess", "Astra 推断 · 子项目", true);
    }
  }
  return { nodes, edges };
}

// Deterministic force layout. A spatial grid bounds collision checks, and
// the solver stops completely when idle. No simulation on pan or zoom.
// Pack disconnected components separately. A lone note must never acquire
// an edge just because it is close to a hub on screen.
function placeNetwork(list, edges, ratio, focus) {
  const adj = new Map(list.map((n) => [n, []]));
  for (const e of edges) {
    adj.get(e.a).push(e);
    adj.get(e.b).push(e);
  }
  const seen = new Set(),
    parts = [],
    singles = [];
  for (const root of list) {
    if (seen.has(root)) continue;
    if (!adj.get(root).length) {
      root.r = 4;
      singles.push(root);
      continue;
    }
    const nodes = [root],
      links = new Set();
    seen.add(root);
    for (const n of nodes)
      for (const edge of adj.get(n)) {
        links.add(edge);
        const next = edge.a === n ? edge.b : edge.a;
        if (!seen.has(next)) {
          seen.add(next);
          nodes.push(next);
        }
      }
    nodes.sort(
      (a, b) =>
        adj.get(b).length - adj.get(a).length || a.id.localeCompare(b.id),
    );
    solveComponent(nodes, [...links]);
    const center =
      focus &&
      nodes.includes(focus) &&
      adj.get(focus).length === nodes.length - 1
        ? focus
        : nodes[0];
    if (nodes.length <= 12 && adj.get(center).length === nodes.length - 1) {
      center.x = center.y = 0;
      const radius = list.length < 14 ? 117 : 35 + nodes.length * 3;
      nodes
        .filter((n) => n !== center)
        .forEach((n, i) => {
          const theta = ((i + 0.24) * 2 * Math.PI) / (nodes.length - 1);
          n.x = Math.cos(theta) * radius;
          n.y = Math.sin(theta) * radius;
        });
    }
    // Orient long chains with the canvas.
    const extent = (k) => nodes.map((n) => n[k]);
    const cx = (Math.min(...extent("x")) + Math.max(...extent("x"))) / 2;
    const cy = (Math.min(...extent("y")) + Math.max(...extent("y"))) / 2;
    let radius = 0;
    for (const n of nodes) {
      n.x -= cx;
      n.y -= cy;
      radius = Math.max(radius, Math.hypot(n.x, n.y) + n.r);
    }
    parts.push({ nodes, radius: radius + 10 });
  }
  parts.sort((a, b) => b.radius - a.radius);
  const packed = [];
  const aspect = Math.max(0.6, Math.min(2.2, ratio || 1.5));
  const area = parts.reduce((a, p) => a + p.radius ** 2, 0);
  const step = Math.max(7, Math.sqrt(area / Math.max(1, parts.length)) * 0.36);
  let spread = 0;
  for (const p of parts) {
    let x = 0,
      y = 0;
    for (let i = 0; i < 10000; i++) {
      x = Math.cos(i * 2.399963) * step * Math.sqrt(i * aspect);
      y = Math.sin(i * 2.399963) * step * Math.sqrt(i / aspect);
      if (
        !packed.some(
          (q) => (x - q.x) ** 2 + (y - q.y) ** 2 < (p.radius + q.radius) ** 2,
        )
      )
        break;
    }
    for (const n of p.nodes) {
      n.x += x;
      n.y += y;
    }
    spread = Math.max(
      spread,
      Math.hypot(x / Math.sqrt(aspect), y * Math.sqrt(aspect)) + p.radius,
    );
    packed.push({ x, y, radius: p.radius });
  }
  singles.sort((a, b) => a.id.localeCompare(b.id));
  let i = 0;
  const spacing = packed.length ? Math.max(16, spread * 0.043) : 27;
  for (const n of singles) {
    do {
      n.x = Math.cos(i * 2.399963) * spacing * Math.sqrt(i * aspect);
      n.y = Math.sin(i * 2.399963) * spacing * Math.sqrt(i / aspect);
      i++;
    } while (
      packed.some(
        (q) => (n.x - q.x) ** 2 + (n.y - q.y) ** 2 < (q.radius + 7) ** 2,
      )
    );
  }
}

// Reuse the expensive force pass across reloads. Only anonymous geometry is
// stored. Labels, note IDs, project names and the edges never leave the page.
// Each lookup requires a freshly authorized component of exactly this shape.
const positions = new Map();
function solveComponent(nodes, edges) {
  if (nodes.length < 13) return solve(nodes, edges);
  const index = new Map(nodes.map((n, i) => [n, i]));
  let hash = 2166136261, check = 5381;
  function mix(x) {
    hash = Math.imul(hash ^ x, 16777619);
    check = Math.imul(check, 33) ^ x;
  }
  for (const n of nodes) {
    mix(n.type === "note" ? 0 : 1);
    mix(n.near.size);
  }
  for (const e of edges) {
    mix(index.get(e.a));
    mix(index.get(e.b));
  }
  const key = [nodes.length, edges.length, hash, check].join(".");
  const slot = "eternityx-layout-v1-" + (hash & 15);
  let points = positions.get(key);
  if (!points) {
    try {
      const saved = JSON.parse(localStorage.getItem(slot));
      if (saved?.key === key) points = saved.points;
    } catch {}
  }
  if (Array.isArray(points) && points.length === 3 * nodes.length &&
      points.every((x,i) => Number.isFinite(x) && Math.abs(x) < 1e6 &&
        (i % 3 !== 2 || (x >= 5 && x <= 18)))) {
    nodes.forEach((n, i) => {
      n.x = points[3*i]; n.y = points[3*i+1]; n.r = points[3*i+2];
    });
    return;
  }
  solve(nodes, edges);
  if (nodes.length > 5000) return;
  points = nodes.flatMap(n => [n.x,n.y,n.r]);
  if (positions.size >= 32) positions.delete(positions.keys().next().value);
  positions.set(key, points);
  try { localStorage.setItem(slot, JSON.stringify({key, points})); } catch {}
}

function solve(list, edges) {
  if (!list.length) return;
  const hash = (s) => {
    let n = 2166136261;
    for (const c of s) n = Math.imul(n ^ c.charCodeAt(0), 16777619);
    return (n >>> 0) / 4294967296;
  };
  const hubs = list.filter((n) => n.type !== "note" || n.near.size > 2);
  const r = Math.sqrt(list.length) * 13;
  const points = new Set(list),
    seeded = new Set();
  const scatter = (n, i, total, rad) => {
    const a = 2.399963 * i,
      d = rad * Math.sqrt((i + 0.5) / total);
    n.x = Math.cos(a) * d * 1.3;
    n.y = Math.sin(a) * d;
    seeded.add(n);
  };
  hubs.sort((a, b) => b.near.size - a.near.size || a.id.localeCompare(b.id));
  hubs.forEach((n, i) => scatter(n, i, hubs.length, r * 0.9));
  const rest = list
    .filter((n) => !seeded.has(n))
    .sort((a, b) => a.id.localeCompare(b.id));
  rest.forEach((n, i) => {
    const center = [...n.near].find((m) => seeded.has(m) && points.has(m));
    if (center) {
      const a = 6.28 * hash(n.id + "!"),
        d = 30 + hash(":" + n.id) * 40;
      n.x = center.x + Math.cos(a) * d;
      n.y = center.y + Math.sin(a) * d;
    } else scatter(n, i, rest.length, r);
  });
  for (const n of list) {
    n.vx = n.vy = 0;
    n.r =
      n.type === "note"
        ? 5 + Math.min(6, Math.sqrt(n.near.size) * 1.2)
        : 8 + Math.min(10, Math.sqrt(n.near.size) * 1.5);
  }
  const rounds = list.length > 1500 ? 34 : 75;
  for (let step = 0; step < rounds; step++) {
    // Keep large hubs separate so the spokes of adjacent clusters remain legible.
    const anchors = hubs.slice(0, 120);
    for (let i = 0; i < anchors.length; i++)
      for (let j = 0; j < i; j++) {
        const a = anchors[i],
          b = anchors[j];
        const x = a.x - b.x,
          y = a.y - b.y,
          d = Math.hypot(x, y) || 0.01;
        const spacing =
          72 + 20 * (Math.sqrt(a.near.size) + Math.sqrt(b.near.size));
        if (d > spacing) continue;
        const f = (0.15 * (spacing - d)) / d;
        a.vx += x * f;
        a.vy += y * f;
        b.vx -= x * f;
        b.vy -= y * f;
      }
    const grid = new Map();
    for (const n of list) {
      const gx = Math.floor(n.x / 68),
        gy = Math.floor(n.y / 68);
      const key = gx + gy * 65536;
      for (let i = -1; i <= 1; i++)
        for (let j = -1; j <= 1; j++) {
          const cell = grid.get(key + i + j * 65536);
          if (!cell) continue;
          for (const m of cell) {
            const x = n.x - m.x || 0.01,
              y = n.y - m.y || 0.01;
            const dd = x * x + y * y;
            if (dd >= 4624) continue;
            const d = Math.sqrt(dd);
            const force =
              (Math.max(0, m.r + n.r + 10 - d) * 0.29 +
                Math.min(4, 100 / dd) * (1 - d / 68)) /
              d;
            n.vx += x * force;
            n.vy += y * force;
            m.vx -= x * force;
            m.vy -= y * force;
          }
        }
      if (!grid.has(key)) grid.set(key, []);
      grid.get(key).push(n);
    }
    for (const { a, b, kind } of edges) {
      const x = a.x - b.x,
        y = a.y - b.y,
        d = Math.sqrt(x * x + y * y) || 0.01;
      const size = Math.max(a.near.size, b.near.size);
      const target =
        kind === "folder" && b.type === "directory"
          ? 105
          : 43 + Math.sqrt(size) * 5;
      const f = ((d - target) * (kind === "guess" ? 0.016 : 0.062)) / d;
      a.vx -= f * x;
      a.vy -= f * y;
      b.vx += f * x;
      b.vy += f * y;
    }
    for (const n of list) {
      const k = 0.73 / Math.max(1, Math.sqrt(n.near.size) * 0.65);
      n.vx = (n.vx - n.x * 0.0018) * k;
      n.vy = (n.vy - n.y * 0.003) * k;
      n.x += Math.min(11, Math.max(-11, n.vx));
      n.y += Math.min(11, Math.max(-11, n.vy));
    }
  }
}

window.eternityxNetwork = (() => {
  const colors = {
    fact: "#3285f4",
    decision: "#ee9037",
    experience: "#13ad91",
    preference: "#a372ed",
    entity: "#ed699a",
    event: "#32accf",
    directory: "#7485b1",
    project: "#6555ed",
  };
  const lines = {
    folder: ["目录", "#8498c1"],
    project: ["项目", "#7f60eb"],
    record: ["已记录", "#00ad8c"],
    sota: ["SOTA", "#169fc7"],
    guess: ["推断", "#e69a35"],
  };
  let enabled = true,
    selection = "",
    term = "",
    filter = "",
    linked = false,
    initial = true,
    local = false,
    camera,
    scene,
    source,
    projects,
    projectState,
    waiting,
    observer,
    frame,
    pending = "";
  const muted = new Set();
  const keyOf = (name, branch) =>
    "p:" +
    JSON.stringify([name.normalize("NFKC").trim().toLowerCase(), branch || ""]);
  const switcher =
    () => `<div class="net-switch" role="group" aria-label="图谱布局">
    <button data-layout="net" aria-pressed="${enabled}">关系脑图</button>
    <button data-layout="tree" aria-pressed="${!enabled}">分支图</button></div>`;
  function detach() {
    observer?.disconnect();
    observer = null;
    cancelAnimationFrame(frame);
  }
  function reset(clear = false) {
    detach();
    source = scene = camera = waiting = null;
    projectState = selection = term = filter = pending = "";
    initial = true;
    local = linked = false;
    projects = null;
    muted.clear();
    if (clear) enabled = true;
  }
  function selectMode(value) {
    initial = true;
    enabled = value;
    camera = null;
    selection = term = filter = "";
    local = linked = false;
    muted.clear();
    category = categoryQuery = idx = "";
    opened = false;
    branches.focus();
    render();
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("#memory [data-layout]");
    if (b && (b.dataset.layout === "net") !== enabled) selectMode(!enabled);
  });
  function openProject(name, branch) {
    pending = keyOf(name, branch);
    enabled = true;
    term =
      filter =
      selection =
      category =
      categoryQuery =
      until =
      idx =
      paneSelection[0] =
        "";
    local = linked = false;
    camera = null;
    muted.clear();
    workspace.navigate("map");
  }
  function loadProjects(d) {
    projects = d.enabled
      ? {groups: d.groups, auto_projects: d.auto_projects,
         auto_families: d.auto_status && d.auto_families,
         archives: window.eternityxAutomation?.archivesFor?.(d.archives, d.semantics) || d.archives || []}
      : {groups: [], archives: []};
    projectState = "ready";
  }
  function prepare(tree, snapshot, status, label) {
    if (source !== graphOwner()) {
      source = graphOwner();
      projectState = "loading";
      projects = null;
      scene = null;
      waiting = null;
    }
    if (projectState === "loading" && status !== "loading" && !waiting) {
      if (snapshot.projects) {
        loadProjects(discoveryView(snapshot.projects));
      } else if (status === "failed") {
        projectState = "failed";
      } else {
        // Compatible with a Studio server from before the combined projection.
        const ticket = (waiting = {}),
          current = () => ticket === waiting && graphOwner() === source;
        discoverySnapshot().then((d) => {
          if (current()) loadProjects(d);
        })
        .catch(() => {
          if (current()) projectState = "failed";
        })
        .finally(() => {
          if (current() && enabled && $("#graph.net")) {
            const typing = document.activeElement?.closest(".net-bar input");
            const pos = typing?.selectionStart;
            render(true);
            if (typing) {
              const input = $("#graph.net input");
              input?.focus({ preventScroll: true });
              input?.setSelectionRange(pos, pos);
            }
          }
        });
      }
    }
    if (
      !scene ||
      scene.snapshot !== snapshot ||
      scene.projects !== projects ||
      scene.until !== until
    ) {
      const data = networkData(
        tree,
        snapshot,
        projects,
        store.user,
        label,
        status === "ready",
      );
      scene = { ...data, snapshot, projects, until, status };
      camera = null;
    }
    scene.status = status;
    if (initial && status !== "loading" && projectState !== "loading") {
      initial = false;
      linked =
        !idx && !term && scene.nodes.size > 90 && scene.edges.length > 30;
    }
    if (pending && projectState !== "loading") {
      if (scene.nodes.has(pending)) {
        selection = pending;
        local = true;
      } else notice("当前范围内没有可核对的项目关联。");
      pending = "";
    }
    if (idx) {
      if (!scene.nodes.get(idx)?.near.size) linked = false;
      if (selection !== idx) {
        local = false;
        filter = term = "";
        camera = null;
      }
      selection = idx;
    } else if (scene.nodes.get(selection)?.note) selection = "";
    if (
      !scene.nodes.has(selection) &&
      status !== "loading" &&
      projectState !== "loading"
    )
      selection = "";
    if (!selection) local = false;
  }
  function markup() {
    return `<div id="graph" class="net">
      <div class="net-bar">
        <label>${I("Search")}<input type="search" aria-label="定位图中节点" autocomplete="off" placeholder="搜索节点" value="${esc(term)}"></label>
        <select aria-label="节点类型"><option value="">全部类型</option>${Object.entries(
          { ...kinds, project: "项目", directory: "目录" },
        )
          .map(
            ([k, v]) =>
              `<option value="${k}" ${filter === k ? "selected" : ""}>${v}</option>`,
          )
          .join("")}</select>
        <button data-net="linked" aria-pressed="${linked}">仅看关联</button>
        <button data-net="local" aria-pressed="${local}" ${selection ? "" : "disabled"}>只看邻居</button>
      </div>
      <div class="net-stage"><canvas id="map" tabindex="0" aria-label="记忆关系脑图。方向键浏览节点，回车选中，滚轮或双指缩放"></canvas>
      <div class="net-tip" hidden></div><div class="net-msg" role="status"></div>
      <div class="net-buttons">${btn("Minus", "缩小", "netMinus")}${btn("Focus", "适应窗口", "netFit")}${btn("Plus", "放大", "netPlus")}</div></div>
      <div class="net-bottom"><span class="net-count"></span><button type="button" data-net="index">节点列表</button><div>${Object.entries(
        lines,
      )
        .map(
          ([k, [v, c]]) =>
            `<button data-edge-filter="${k}" aria-pressed="${!muted.has(k)}"><i style="color:${c}"></i>${v}</button>`,
        )
        .join("")}</div></div>
    </div>`;
  }
  function panel() {
    return '<div class="net-panel"></div>';
  }
  function mount() {
    observer?.disconnect();
    cancelAnimationFrame(frame);
    const data = scene,
      graph = $("#graph"),
      canvas = graph.querySelector("canvas"),
      ctx = canvas.getContext("2d");
    const msg = graph.querySelector(".net-msg"),
      tip = graph.querySelector(".net-tip"),
      search = graph.querySelector("input");
    const side = $("#memory .net-panel");
    const live = () => graph.isConnected && scene === data;
    const nodes = data.nodes,
      chosen = nodes.get(selection);
    let list = [],
      edges = [],
      near = new Set(),
      hover,
      highlight,
      scale = 1,
      w = 0,
      h = 0,
      more = 50;
    const title = (n) =>
      n.type === "project"
        ? "项目"
        : n.type === "directory"
          ? "目录"
          : kinds[n.kind];
    const widths = new WeakMap();
    const totals = new Map();
    let lastTerm, lastList, matches, lastTip, queued = false;
    function resultsForTerm() {
      if (lastList !== list || lastTerm !== term) {
        lastList = list;
        lastTerm = term;
        const needle = term.trim().toLowerCase();
        matches = new Set(list.filter(n => n.name.toLowerCase().includes(needle)));
      }
      return matches;
    }
    const color = (n) => colors[n.kind] || colors.directory;
    const other = (e, n) => (e.a === n ? e.b : e.a);
    const edgeName = (e, n) =>
      e.directed ? (n === e.a ? "→ " : "← ") + e.text : e.text;
    function card(n, text) {
      return `<button class="item" data-pick="${esc(n.id)}"><i style="color:${color(n)}"></i><span class="truncate">${esc(n.name)}<small>${esc(text)}</small></span>${I("ChevronRight")}</button>`;
    }
    function sidebar() {
      if (!side) return;
      const results = term ? [...resultsForTerm()] : chosen ? [...near] : list;
      const sorted = results
        .slice()
        .sort(
          (a, b) =>
            Number(b.type === "project") - Number(a.type === "project") ||
            b.near.size - a.near.size,
        );
      const info = chosen && !term;
      side.innerHTML = `<div class="asidehd split"><b>${info ? title(chosen) + "关联" : term ? "搜索结果" : "图谱概览"}</b>
        <div class="onlymobile">${btn("X", "关闭详情", "dismiss")}</div>
        ${chosen ? '<button class="action" data-overview>返回全图</button>' : ""}</div>
        ${
          info
            ? `<h2>${esc(chosen.name)}</h2><small>${near.size} 个直接相邻节点</small>`
            : `<div class="net-stats">${[
                ["note", "记忆"],
                ["project", "项目"],
                ["directory", "目录"],
              ]
                .map(
                  ([t, s]) =>
                    `<div><strong>${totals.get(t) || 0}</strong>${s}</div>`,
                )
                .join("")}</div>`
        }
        <section class="block"><h3>${info ? "相邻节点" : term ? "匹配节点" : "探索节点"} <small>${results.length}</small></h3>
        ${
          sorted
            .slice(0, more)
            .map((n) =>
              card(
                n,
                info
                  ? chosen.links
                      .filter(
                        (e) => !muted.has(e.kind) && other(e, chosen) === n,
                      )
                      .map((e) => edgeName(e, chosen))
                      .join(" · ")
                  : title(n) + " · " + n.near.size + " 个相邻节点",
              ),
            )
            .join("") || '<p class="muted">暂无匹配节点</p>'
        }
        ${results.length > more ? '<button class="action" data-more-nodes>查看更多</button>' : ""}</section>
        <p class="muted">蓝色点线是 SOTA 自动关联，橙色虚线是推断。选中记忆可查看关系类型。</p>`;
    }
    const update = () => {
      if (queued || !live()) return;
      queued = true;
      frame = requestAnimationFrame(() => {
        queued = false;
        if (live()) draw();
      });
    };
    function build() {
      const kept = data.edges.filter((e) => !muted.has(e.kind));
      near = new Set(
        chosen
          ? chosen.links
              .filter((e) => !muted.has(e.kind))
              .map((e) => other(e, chosen))
          : [],
      );
      const core = [...nodes.values()].filter((n) =>
        local ? n === chosen || near.has(n) : !filter || n.kind === filter,
      );
      const included = new Set(core);
      if (filter && !local)
        for (const n of core)
          for (const e of n.links) {
            if (!muted.has(e.kind)) included.add(other(e, n));
          }
      edges = kept.filter((e) => included.has(e.a) && included.has(e.b));
      const connected = new Set(edges.flatMap((e) => [e.a, e.b]));
      list = [...included].filter((n) => !linked || connected.has(n));
      totals.clear();
      for (const n of list) totals.set(n.type, (totals.get(n.type) || 0) + 1);
      const layout = JSON.stringify([
        filter,
        linked,
        local ? selection : null,
        [...muted],
      ]);
      if (data.layout !== layout) {
        placeNetwork(
          list,
          edges,
          canvas.clientWidth / Math.max(1, canvas.clientHeight),
          local ? chosen : null,
        );
        data.layout = layout;
        camera = null;
      }
      graph.querySelector(".net-count").textContent =
        list.length + " 节点 · " + edges.length + " 连线";
      graph
        .querySelector("[data-net=linked]")
        .setAttribute("aria-pressed", linked);
      graph.querySelector("[data-net=linked]").title = linked
        ? "取消筛选，显示未关联记忆"
        : "隐藏没有可见连线的节点";
      graph
        .querySelector("[data-net=local]")
        .setAttribute("aria-pressed", local);
      const types = new Set(data.edges.filter(e => included.has(e.a) && included.has(e.b)).map(e => e.kind));
      for (const b of graph.querySelectorAll("[data-edge-filter]")) {
        const kind = b.dataset.edgeFilter;
        b.hidden = !types.has(kind) && !muted.has(kind);
        b.setAttribute("aria-pressed", !muted.has(kind));
      }
      graph.querySelector('[data-net="index"]').disabled = !list.length;
      search.value = term;
      graph.querySelector("select").value = filter;
      sidebar();
      if (w) resize();
    }
    function resize() {
      if (!live()) return;
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      if (!w || !h) return;
      const dpi = Math.min(devicePixelRatio || 1, 2);
      const width = Math.floor(w * dpi), height = Math.floor(h * dpi);
      if (canvas.width !== width) canvas.width = width;
      if (canvas.height !== height) canvas.height = height;
      ctx.setTransform(dpi, 0, 0, dpi, 0, 0);
      const xs = list.map((n) => n.x),
        ys = list.map((n) => n.y);
      const left = Math.min(0, ...xs),
        right = Math.max(0, ...xs),
        top = Math.min(0, ...ys),
        bottom = Math.max(0, ...ys);
      scale = Math.max(
        0.015,
        Math.min(
          1.9,
          (w - 64) / (right - left + 44),
          (h - 78) / (bottom - top + 44),
        ),
      );
      if (!camera)
        camera = { x: (left + right) / 2, y: (top + bottom) / 2, z: 1 };
      update();
    }
    function draw() {
      if (!camera || !live()) return;
      const style = getComputedStyle(graph);
      const strong = style.getPropertyValue("--text"),
        base = style.getPropertyValue("--panel");
      const zoom = camera.z * scale;
      ctx.clearRect(0, 0, w, h);
      const hot = hover || chosen,
        lit = new Set(hot ? [hot] : []);
      if (hot)
        for (const e of hot.links)
          if (!muted.has(e.kind)) lit.add(other(e, hot));
      if (term) for (const n of resultsForTerm()) lit.add(n);
      const emphasis = !!(hot || term);
      const visible = [];
      const radiusScale = Math.min(1.6, Math.pow(zoom, 0.81));
      for (const n of list) {
        n.sx = (n.x - camera.x) * zoom + w / 2;
        n.sy = (n.y - camera.y) * zoom + h / 2;
        n.radius = Math.max(
          1.6,
          n.r * radiusScale,
        );
        if (n.sx > -24 && n.sx < w + 24 && n.sy > -24 && n.sy < h + 24)
          visible.push(n);
      }
      for (const e of edges) {
        const a = e.a,
          b = e.b,
          bright = a === hot || b === hot;
        if ((a.sx < -24 && b.sx < -24) || (a.sy < -24 && b.sy < -24) ||
            (a.sx > w + 24 && b.sx > w + 24) || (a.sy > h + 24 && b.sy > h + 24)) continue;
        ctx.strokeStyle = lines[e.kind][1];
        ctx.lineWidth = bright ? 2 : e.kind === "folder" ? 1.05 : 1.6;
        ctx.globalAlpha = emphasis
          ? bright
            ? 0.98
            : 0.085
          : e.kind === "folder"
            ? 0.68
            : 0.9;
        ctx.setLineDash(
          e.kind === "sota" ? [2, 3] : e.kind === "guess" ? [4, 4] : [],
        );
        ctx.beginPath();
        ctx.moveTo(a.sx, a.sy);
        ctx.lineTo(b.sx, b.sy);
        ctx.stroke();
        if (e.directed) {
          const t = Math.atan2(b.sy - a.sy, b.sx - a.sx);
          const x = b.sx - (b.radius + 2) * Math.cos(t),
            y = b.sy - (b.radius + 2) * Math.sin(t);
          ctx.beginPath();
          for (const sign of [-1, 1]) {
            ctx.moveTo(x, y);
            ctx.lineTo(
              x - 7 * Math.cos(t + sign * 0.5),
              y - 7 * Math.sin(t + sign * 0.5),
            );
          }
          ctx.stroke();
        }
      }
      ctx.setLineDash([]);
      function dot(n) {
        const { sx: x, sy: y, radius: r } = n;
        const bold = lit.has(n),
          main = n === hot || n === chosen;
        const alpha =
          emphasis && !bold
            ? 0.18
            : n.near.size === 0 && edges.length
              ? 0.55
              : 1;
        ctx.fillStyle = ctx.strokeStyle = color(n);
        if (main || n.type === "project" || (term && resultsForTerm().has(n))) {
          ctx.globalAlpha = alpha * 0.17;
          ctx.beginPath();
          ctx.arc(x, y, r + 7, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.globalAlpha = alpha;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = base;
        ctx.lineWidth = Math.min(1.3, r / 5);
        ctx.stroke();
        if (n.type !== "note") {
          ctx.fillStyle = base;
          ctx.beginPath();
          ctx.arc(
            x,
            y,
            r * (n.type === "directory" ? 0.6 : 0.3),
            0,
            Math.PI * 2,
          );
          ctx.fill();
        }
        if (main) {
          ctx.strokeStyle = color(n);
          ctx.lineWidth = 1.8;
          ctx.beginPath();
          ctx.arc(x, y, r + 3, 0, Math.PI * 2);
          ctx.stroke();
        }
      }
      visible.forEach(dot);
      ctx.globalAlpha = 1;
      const used = [];
      const weight = (n) =>
        n === hot
          ? 10000
          : lit.has(n)
            ? 2000 + n.near.size
            : n.type === "project"
              ? 1000
              : n.near.size;
      visible.sort((a, b) => weight(b) - weight(a));
      const limit = Math.max(5, Math.floor((w * h) / 21000));
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.lineJoin = "round";
      for (const n of visible) {
        if (used.length >= limit) break;
        if (emphasis && !lit.has(n)) continue;
        if (
          n.type === "directory" &&
          n.near.size < 3 &&
          list.length > 60 &&
          camera.z < 1.4 &&
          !lit.has(n)
        )
          continue;
        if (
          n.type === "note" &&
          !lit.has(n) &&
          list.length > 55 &&
          camera.z < 1.55 &&
          n.near.size < 3
        )
          continue;
        const text = n.name.length > 14 ? n.name.slice(0, 13) + "…" : n.name;
        ctx.font =
          (n.type === "note" ? "500 11.5" : "600 12.5") +
          'px -apple-system,"PingFang SC",sans-serif';
        if (!widths.has(n)) widths.set(n,ctx.measureText(text).width / 2 + 5);
        const half = widths.get(n);
        const x = Math.min(w - half - 3, Math.max(half + 3, n.sx)),
          y = n.sy + n.radius + 12;
        if (
          y < 10 ||
          y > h - 12 ||
          used.some(
            (b) => Math.abs(y - b.y) < 20 && Math.abs(x - b.x) < half + b.half,
          )
        )
          continue;
        used.push({ x, y, half });
        ctx.lineWidth = 4;
        ctx.strokeStyle = base;
        ctx.strokeText(text, x, y);
        ctx.fillStyle = strong;
        ctx.fillText(text, x, y);
      }
      const count = term ? resultsForTerm().size : 0;
      const message = !list.length
        ? "当前筛选下没有节点"
        : term
          ? count + " 个匹配 · 回车定位"
          : data.status === "failed"
            ? "目录和关联未载入"
            : projectState === "failed"
              ? "项目关联未载入"
              : data.status === "loading" || projectState === "loading"
                ? "正在核对关联…"
                : local
                  ? "正在查看直接邻居"
                  : edges.length ? "" : "当前范围暂无可见关联，可用节点列表定位";
      if (msg.textContent !== message) msg.textContent = message;
      if (msg.hidden !== !message) msg.hidden = !message;
      if (hover) {
        if (tip.hidden) tip.hidden = false;
        if (lastTip !== hover) tip.innerHTML = `<b>${esc(hover.name)}</b><small>${esc(title(hover))} · ${hover.near.size} 个相邻节点${hover.note ? " · " + esc(hover.note.updated.slice(0, 10)) : ""}</small>`;
        lastTip = hover;
        tip.style.left =
          Math.max(
            6,
            Math.min(w - tip.offsetWidth - 6, hover.sx - tip.offsetWidth / 2),
          ) + "px";
        tip.style.top =
          Math.max(4, hover.sy - hover.radius - tip.offsetHeight - 8) + "px";
      } else if (!tip.hidden) tip.hidden = true;
    }
    function pick(n, center = false) {
      if (!n) {
        selection = idx = category = term = "";
        local = opened = false;
        camera = null;
        render();
        return;
      }
      if (center && camera) {
        camera.x = n.x;
        camera.y = n.y;
        camera.z = Math.max(camera.z, 1.6);
      }
      term = "";
      selection = n.id;
      if (n.note) jump(n.id, true);
      else {
        idx = category = categoryQuery = "";
        opened = narrow();
        render();
      }
    }
    function hit(x, y) {
      let found,
        best = Infinity;
      for (const n of list) {
        const d = (n.sx - x) ** 2 + (n.sy - y) ** 2;
        if (d < best && d < Math.max(10, n.radius + 4) ** 2) {
          best = d;
          found = n;
        }
      }
      return found;
    }
    function zoomAt(f, x = w / 2, y = h / 2) {
      if (!camera) return;
      const next = Math.max(0.24, Math.min(14, camera.z * f));
      const delta = (1 / camera.z - 1 / next) / scale;
      camera.x += (x - w / 2) * delta;
      camera.y += (y - h / 2) * delta;
      camera.z = next;
      update();
    }
    const touches = new Map();
    let drag, dist;
    function coords(e) {
      const r = canvas.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    }
    function gap() {
      const [a, b] = touches.values();
      return Math.max(1, Math.hypot(a.x - b.x, a.y - b.y));
    }
    canvas.onwheel = (e) => {
      e.preventDefault();
      const { x, y } = coords(e);
      zoomAt(
        Math.exp(
          -Math.sign(e.deltaY) * Math.min(0.25, Math.abs(e.deltaY) * 0.005),
        ),
        x,
        y,
      );
    };
    canvas.onpointerdown = (e) => {
      if (e.button !== 0 || !camera) return;
      const p = coords(e);
      canvas.setPointerCapture(e.pointerId);
      touches.set(e.pointerId, p);
      hover = null;
      if (touches.size === 1) drag = { ...p, node: hit(p.x, p.y) };
      else {
        drag = null;
        dist = gap();
      }
    };
    canvas.onpointermove = (e) => {
      if (!camera) return;
      const p = coords(e),
        prev = touches.get(e.pointerId);
      if (!prev) {
        const n = hit(p.x, p.y);
        if (hover !== n) {
          hover = n;
          canvas.style.cursor = n ? "pointer" : "grab";
          update();
        }
        return;
      }
      touches.set(e.pointerId, p);
      if (touches.size >= 2) {
        const [a, b] = touches.values(),
          d = gap();
        zoomAt(d / dist, (a.x + b.x) / 2, (a.y + b.y) / 2);
        dist = d;
        return;
      }
      if (!drag) return;
      drag.moved ||= Math.hypot(p.x - drag.x, p.y - drag.y) > 4;
      if (!drag.moved) return;
      const dx = (p.x - prev.x) / (camera.z * scale),
        dy = (p.y - prev.y) / (camera.z * scale);
      if (drag.node) {
        drag.node.x += dx;
        drag.node.y += dy;
      } else {
        camera.x -= dx;
        camera.y -= dy;
      }
      update();
    };
    canvas.onpointerup = (e) => {
      touches.delete(e.pointerId);
      if (drag && !drag.moved) pick(drag.node);
      drag = null;
    };
    canvas.onpointercancel = canvas.onlostpointercapture = (e) => {
      if (touches.delete(e.pointerId)) drag = null;
    };
    canvas.onpointerleave = () => {
      hover = null;
      update();
    };
    canvas.onkeydown = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        pick(null);
      }
      if (e.key === "Enter" && hover) pick(hover);
      if (e.key === "+" || e.key === "-") zoomAt(e.key === "+" ? 1.35 : 0.74);
      if (!e.key.startsWith("Arrow") || !list.length) return;
      e.preventDefault();
      const dir = ["ArrowRight", "ArrowDown"].includes(e.key) ? 1 : -1;
      highlight = ((highlight ?? -1) + dir + list.length) % list.length;
      hover = list[highlight];
      camera.x = hover.x;
      camera.y = hover.y;
      update();
    };
    search.oninput = () => {
      term = search.value;
      more = 50;
      hover = null;
      if (term && (linked || filter || local)) {
        linked = local = false;
        filter = "";
        build();
      } else {
        sidebar();
        update();
      }
    };
    search.onkeydown = (e) => {
      if (e.key === "Enter") {
        const hits = [...resultsForTerm()];
        const n =
          hits.find(
            (x) => x.name.toLowerCase() === term.trim().toLowerCase(),
          ) || hits[0];
        if (n) pick(n, true);
      }
    };
    graph.querySelector("select").onchange = (e) => {
      filter = e.target.value;
      local = false;
      term = selection = idx = category = "";
      render();
    };
    graph.onclick = (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      const key = b.dataset.edgeFilter,
        op = b.dataset.net;
      if (op === "index") {
        popup("节点列表", '<input id="nodeQuery" type="search" aria-label="按名称查找节点" placeholder="按名称查找节点" autocomplete="off"><div id="nodeChoices"></div>');
        const field = $("#nodeQuery"), choices = $("#nodeChoices");
        field.value = term;
        const show = () => {
          const text = field.value.trim().toLowerCase();
          const rows = list.filter(n => n.name.toLowerCase().includes(text));
          choices.innerHTML = rows.slice(0, 80).map(n => card(n, title(n))).join("") ||
            '<p class="muted">没有匹配的节点</p>';
          if (rows.length > 80) choices.insertAdjacentHTML("beforeend", '<p>已显示前 80 条，请输入更具体的名称。</p>');
        };
        field.oninput = show;
        choices.onclick = event => {
          const id = event.target.closest("[data-pick]")?.dataset.pick;
          if (!id || !live() || !nodes.has(id)) return;
          modal.close();
          pick(nodes.get(id), true);
        };
        show();
        field.focus();
        return;
      }
      if (key) {
        if (!muted.delete(key)) muted.add(key);
      } else if (op === "linked") {
        linked = !linked;
        initial = false;
      } else if (op === "local") local = !local;
      else if (b.dataset.cmd === "netFit") {
        camera = null;
        resize();
        return;
      } else if (b.dataset.cmd === "netPlus") return zoomAt(1.35);
      else if (b.dataset.cmd === "netMinus") return zoomAt(0.74);
      else return;
      hover = null;
      build();
    };
    if (side)
      side.onclick = (e) => {
        const b = e.target.closest("button");
        if (!b) return;
        if (b.hasAttribute("data-overview")) pick(null);
        if (b.hasAttribute("data-more-nodes")) {
          more += 50;
          sidebar();
        }
        if (b.dataset.pick) pick(nodes.get(b.dataset.pick), true);
      };
    build();
    observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();
  }
  return {
    reset,
    detach,
    get failed() { return projectState === "failed"; },
    prepare,
    mount,
    markup,
    panel,
    switcher,
    openProject,
    restoreTree() {
      enabled = false;
    },
    get enabled() {
      return enabled;
    },
    selectMode,
  };
})();
