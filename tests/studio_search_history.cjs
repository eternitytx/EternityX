// Exercise browser history with synthetic, intercepted state. No live Studio.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

async function exercise(browser, width) {
  const page = await browser.newPage({viewport:{width, height:740}});
  page.setDefaultTimeout(3500);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  const notes = Array.from({length:46}, (_, i) => ({
    id:(i+1).toString(16).padStart(32,"0"), title:"日程 " + (i+1), body:"会议安排 " + i,
    kind:"fact", status:"active", revision:1, scope:"private", owner:"demo",
    client:"Studio", updated:"2026-04-02T12:00:00Z", related:[],
  }));
  const state = {user:"demo", project:"synthetic", version:"v1", graph_version:"content1", protection_epoch:"a".repeat(64),
    prefs:{theme:"a", mode:"dark", view:1}, clients:[], calls:[], notes};
  let searches = 0;
  await page.route("**/*", r => {
    const u = new URL(r.request().url()), p = u.pathname;
    if (u.origin !== "https://studio.invalid") return r.abort();
    if (/^\/(?:[\w.-]+\.(?:css|js))?$/.test(p))
      return r.fulfill({path:path.join(__dirname,"../src/studio",p === "/" ? "index.html" : p)});
    if (p === "/studio/session") return r.fulfill({json:{session:"fixture"}});
    if (p === "/studio/state") return r.fulfill({json:state});
    if (p === "/studio/version")
      return r.fulfill({json:{version:state.version,protection_epoch:state.protection_epoch}});
    if (p === "/studio/search") {
      searches++;
      state.version = "call-" + searches; // The call itself advances activity.
      return r.fulfill({json:{items:[notes[0], {...notes[1],authorized:false}, {...notes[2],revision:0}]}});
    }
    return r.fulfill({json:{}});
  });
  await page.goto("https://studio.invalid/#list");
  const filter = page.getByLabel("筛选当前列表");
  await filter.fill("会议安排");
  await page.locator(".feed").evaluate(feed => {feed.scrollTop = 2000;});
  const top = await page.locator(".feed").evaluate(feed => feed.scrollTop);
  const origin = async () => {
    assert.equal(await filter.inputValue(),"会议安排");
    assert(top > 0);
    assert.equal(await page.locator(".feed").evaluate(feed => feed.scrollTop),top);
  };
  const term = "会议查询";
  const search = async () => {
    await page.click(".ws-search");
    await page.fill("#lookup input",term);
    await page.press("#lookup input","Enter");
    await page.waitForSelector(".search-hit .item");
  };
  const checkSearch = async (route = "list") => {
    await page.waitForFunction(() => modal.open && !opened && document.activeElement.closest(".search-hit"));
    assert.equal(await page.inputValue("#lookup input"),term);
    assert.equal(await page.locator(".search-hit").count(),1);
    assert.deepEqual(await page.evaluate(() => history.state),{studioLayer:"lookup"});
    assert.equal(new URL(page.url()).hash,"#" + route);
  };
  const detail = async () => {
    await page.waitForFunction(() => !modal.open && !document.querySelector("#lookup") &&
      document.activeElement.closest("aside") && document.querySelector("aside h2")?.textContent === "日程 1");
    assert.deepEqual(await page.evaluate(() => history.state),{studioLayer:"detail"});
    assert.equal(new URL(page.url()).hash,"#list");
  };
  const closed = async selector => {
    await page.waitForFunction(s => !modal.open && !opened && !history.state?.studioLayer &&
      !document.querySelector("#found") && document.activeElement.matches(s),selector);
  };
  await search();
  await origin();
  await page.click(".search-hit .item");
  await detail();
  await page.goBack();
  await checkSearch();
  await origin();
  await page.goBack();
  await closed(".ws-search");
  await origin();
  await page.goForward();
  await checkSearch();
  await page.goForward();
  await detail();
  if (width > 880) await page.getByRole("button",{name:"返回搜索结果"}).click();
  else await page.keyboard.press("Escape");
  await checkSearch();
  await page.keyboard.press("Escape");
  await closed(".ws-search");
  await origin();
  assert.equal(searches,1);
  await filter.press("Control+k");
  await page.waitForSelector("#lookup input");
  await page.goBack();
  await closed('[data-field-action="filter"]');
  await origin();
  // Submitted results also survive Back/Forward before a hit is opened.
  await search();
  await page.goBack();
  await closed(".ws-search");
  await page.goForward();
  await page.waitForSelector(".search-hit .item");
  assert.equal(await page.inputValue("#lookup input"),term);
  assert.equal(searches,2);
  await page.click(".search-hit .item");
  await detail();
  state.version = "v2";
  notes[0].revision++;
  notes[0].body = "变更后";
  await page.evaluate(async () => { while (checking) await new Promise(r => setTimeout(r,20)); await checkUpdates(); });
  await page.goBack();
  await page.waitForFunction(() => !opened);
  assert.equal(await page.locator(".search-hit").count(),0);
  assert.notEqual(await page.locator("#lookup input").first().evaluateAll(el => el[0]?.value),term);
  assert.equal(searches,2);
  // A different source hash must not replace the search or duplicate a lookup.
  await page.goto("https://studio.invalid/?home#home");
  await page.fill("#wsLookup input",term);
  await page.press("#wsLookup input","Enter");
  await page.click(".search-hit .item");
  await detail();
  await page.goBack();
  await checkSearch("home");
  await page.goBack();
  await closed("#wsLookup input");
  await page.goForward();
  await checkSearch("home");
  await page.goForward();
  await detail();
  assert.equal(searches,3);
  await page.goBack();
  await checkSearch("home");
  await page.evaluate(() => {
    Object.defineProperty(document,"hidden",{configurable:true,value:true});
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.waitForFunction(() => !modal.open && !document.querySelector("#found"));
  assert.equal(await page.evaluate(() => searchVisits.has(store)),false);
  const persisted = await page.evaluate(() => JSON.stringify([history.state, location.href, sessionStorage, localStorage]));
  for (const text of [term, notes[0].id, notes[1].title, "会议安排"]) assert(!persisted.includes(text));
  assert.deepEqual(errors,[]);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({channel:"chrome", args:["--disable-background-networking"]});
  try {
    for (const width of [390,1360]) await exercise(browser,width);
    console.log("PASS list and home search navigation, position, focus, visibility and single requests");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
