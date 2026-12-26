// Synthetic Studio only. Intercept every request, including the delayed image-tools response.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    args: ["--disable-background-networking"],
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 860 }, serviceWorkers: "block" });
    page.setDefaultTimeout(4500);
    const origin = "https://studio.invalid", errors = [], requests = [], photos = [];
    const state = {
      user: "测试", project: "示例", notes: [], calls: [], clients: [], library: { 示例: 9 },
      version: "fixture", prefs: { theme: "b", mode: "light" },
    };
    const rows = Array.from({ length: 9 }, (_, n) => ({
      id: String(n + 1).repeat(32), title: n ? "示例" + n : "示例唯一", lane: "library", excerpt: "示例摘要",
      source_date: "2026-01-01", category: "示例", topic: "长主题名称", subtopic: "长子类名称",
    }));
    let total = rows.length, hold, ready = false;
    const delayed = new Promise(resolve => { hold = resolve; });
    const gallery = () => ({ items: [], total: 0, engine: { ready }, review: false });
    page.on("pageerror", e => errors.push(e.message));
    page.on("filechooser", () => errors.push("unexpected file picker"));
    await page.route("**/*", route => {
      const req = route.request(), url = new URL(req.url()), uri = url.pathname;
      if (url.origin !== origin) return route.abort();
      if (/^\/(?:\w+\.(?:js|css))?$/.test(uri))
        return route.fulfill({ path: path.join(__dirname, "../src/studio", uri === "/" ? "index.html" : uri) });
      const reply = json => route.fulfill({ json });
      if (uri === "/studio/session") return reply({ session: "synthetic" });
      if (uri === "/studio/state") return reply(state);
      if (uri === "/studio/version") return reply({ version: state.version });
      if (uri === "/studio/library") {
        const body = req.postDataJSON(), { page, limit, query } = body;
        requests.push(body);
        const matches = rows.slice(0, total).filter(r => r.title.includes(query));
        return reply({ total: matches.length, page, limit, items: matches.slice(page * limit, (page + 1) * limit) });
      }
      if (uri === "/studio/images") {
        photos.push(req.postDataJSON());
        if (photos.length === 1) return hold(route);
        return reply(gallery());
      }
      return reply({});
    });
    const loc = selector => page.locator(selector);
    const query = loc("#libsearch input"), next = loc('.pagectrl [aria-label="下一页"]');
    const results = text => loc(".pagectrl").filter({ hasText: text }).waitFor();
    await page.goto(origin + "/#library");
    await results("9 条结果");
    await query.fill("唯一");
    await next.click();
    await results("1 条结果");
    assert.equal(requests.at(-1).page, 0);
    assert.deepEqual(await loc(".docitem strong").allTextContents(), ["示例唯一"]);
    await query.fill("示例");
    await query.press("Enter");
    await results("9 条结果");
    total = 1;
    await next.click();
    await results("1 条结果");
    assert.deepEqual(requests.slice(-2).map(x => x.page), [1, 0]);
    assert.equal(await loc(".docitem").count(), 1);
    total = 9;
    await query.press("Enter");
    await results("9 条结果");
    await next.click();
    await results("2 / 2");
    await loc(".libfilterbtn").click();
    await page.setViewportSize({ width: 390, height: 844 });
    const padding = await loc("#libsearch select:visible").evaluateAll(xs => xs.map(x => getComputedStyle(x).paddingRight));
    assert.deepEqual(padding, Array(6).fill("32px"));
    await page.setViewportSize({ width: 1366, height: 860 });

    const open = () => loc('.libroot [data-cmd="images"]').click();
    await open();
    const held = await delayed, pick = loc('[data-photo="pick"]'), photoQuery = loc("#phSearch input");
    for (const selector of ['[data-photo="upload"]', '[data-photo="pick"]', "#phFile"])
      assert(await loc(selector).isDisabled());
    assert(await photoQuery.isEnabled());
    await page.evaluate(() => {
      const root = document.querySelector("#images"), input = document.querySelector("#phFile");
      const data = new DataTransfer();
      data.items.add(new File(["fixture"], "fixture.png", { type: "image/png" }));
      root.querySelector('[data-photo="pick"]').click();
      input.files = data.files;
      input.dispatchEvent(new Event("change"));
      root.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data }));
      for (const type of ["dragover", "drop"]) root.dispatchEvent(new DragEvent(type, { dataTransfer: data }));
    });
    assert.equal(await loc("#images.drag,.ph-preview").count(), 0);
    await held.fulfill({ json: gallery() });
    await loc(".ph-meta").filter({ hasText: "图片处理工具不可用" }).waitFor();
    assert(await pick.isDisabled());
    assert.equal(photos.length, 1);
    await photoQuery.fill("文字");
    await photoQuery.press("Enter");
    await loc("#phResults h3").filter({ hasText: "搜索结果" }).waitFor();
    assert.deepEqual(photos.at(-1), { op: "search", query: "文字", limit: 24 });
    ready = true;
    await page.getByRole("button", { name: "全部图片" }).click();
    await loc('[data-photo="pick"]:enabled').waitFor();
    for (const exit of [".ph-top [data-cmd]", "Escape", "header .ws-return"]) {
      if (exit === "Escape") await page.keyboard.press(exit);
      else await loc(exit).click();
      await results("2 / 2");
      assert.equal(new URL(page.url()).hash, "#library");
      assert.equal(await query.inputValue(), "示例");
      assert(await loc("#libfilters").isVisible());
      if (exit !== "header .ws-return") await open();
    }
    assert.deepEqual(errors, []);
    console.log("Studio 08/09/12/16 passed. Paging, library return routes, mobile padding and delayed image availability.");
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
