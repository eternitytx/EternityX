// Intercept the web and local Studio transports. No running service is needed.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

async function exercise(browser, web) {
  const origin = web ? "https://studio.invalid" : "http://localhost:7890";
  const page = await browser.newPage({viewport:{width:390, height:844}});
  page.setDefaultTimeout(5000);
  await page.clock.install();
  const errors = [], writes = [];
  page.on("pageerror", error => errors.push(error.message));
  const notes = ["周五", "周六"].map((day, i) => ({
    id:String(i+1).repeat(32), title:day+"安排", body:day+"散步", kind:"fact", owner:"reader",
    scope:"private", revision:1, related:[], client:"Studio", status:"active", updated:"2026-02-10T00:01:02Z"
  }));
  const state = {user:"reader", project:"sample", notes, calls:[], clients:[], prefs:{view:1},
    version:"first", graph_version:"sample-graph", personal_login:web};
  let session = "sample-session", allowed = true, searches = 0, failVersion = 0, failState = 0;
  if (!web) await page.addInitScript(() => sessionStorage.setItem("eternityx-session","sample-session"));
  await page.route("**/*", route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (/^\/(?:[\w.-]+\.(?:css|js))?$/.test(url.pathname))
      return route.fulfill({path:path.join(__dirname,"../src/studio",url.pathname === "/" ? "index.html" : url.pathname)});
    const endpoint = web ? url.pathname : url.pathname.replace(/^\/v1/,"");
    const reply = (json, status = 200) => route.fulfill({json, status});
    if (web && endpoint === "/studio/session") return reply({session});
    if (!web && endpoint === "/capabilities")
      return reply({access:"studio", member:state.user, project:state.project, private:allowed});
    if (endpoint === "/studio/version") return failVersion-- > 0 ? reply({},503) : reply({version:state.version});
    if (endpoint === "/studio/state") return failState-- > 0 ? reply({},503) : reply(state);
    if (endpoint === (web ? "/studio/search" : "/search")) {
      searches++;
      return reply({items:[{...notes[0],authorized:false},notes[1]]});
    }
    if (request.method() === "POST") writes.push(endpoint);
    return reply({});
  });
  await page.goto(origin + "/#list");
  const filter = page.getByLabel("筛选当前列表");
  await filter.fill("周五");
  await page.click(".entry");
  await page.goBack();
  await page.waitForFunction(() => !opened && document.activeElement.matches(".entry"));
  await page.click(".ws-search");
  await page.fill("#lookup input","周六");
  await page.press("#lookup input","Enter");
  await page.click("#found .item");
  const checkDetail = async () => {
    await page.waitForFunction(() => opened && document.activeElement.closest("aside"));
    assert.equal(await page.innerText("aside h2"), "周六安排");
    assert.deepEqual(await page.evaluate(() => history.state), {studioLayer:"detail"});
  };
  const checkSearch = async () => {
    await page.waitForFunction(() => modal.open && document.activeElement.closest(".search-hit"));
    assert.equal(await page.inputValue("#lookup input"),"周六");
    assert.equal(await page.locator(".search-hit").count(),1);
    assert.deepEqual(await page.evaluate(() => history.state), {studioLayer:"lookup"});
  };
  await checkDetail();
  await page.goBack();
  await checkSearch();
  await page.goBack();
  await page.waitForFunction(() => document.activeElement.matches(".ws-search"));
  assert.equal(await filter.inputValue(),"周五");
  assert.equal(await page.innerText(".entry.on strong"),"周五安排");
  await page.goForward();
  await checkSearch();
  await page.goForward();
  await checkDetail();
  await page.keyboard.press("Escape");
  await checkSearch();
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !modal.open && !history.state?.studioLayer);
  assert.equal(searches,1);
  assert.equal(page.url(),origin + "/#list");
  await page.evaluate(() => lastPrefs);
  writes.length = 0;

  const text = "本周安排：周五开会。\n【提醒】2026-04-03 10:30–11:00，地点：二楼（请准时）。";
  const create = async (value = text) => {
    await page.click("header .new");
    // An invalid form does not start a write or disqualify the next recovery.
    await page.click('#edit [data-cmd="status draft"]');
    assert(await page.locator("#edit :invalid").count());
    await page.fill("#edit [name=title]","临时安排");
    await page.fill("#edit textarea",value);
  };
  const disconnect = async () => {
    await page.evaluate(() => dispatchEvent(new Event("offline")));
    assert(await page.isVisible("#retryEditor"));
    assert.equal(await page.locator("#edit").count(),0);
  };
  const connect = async () => {
    await page.evaluate(() => dispatchEvent(new Event("online")));
    await page.waitForFunction(() => store && !reconnectingEditor);
  };
  await create();
  page.once("dialog", d => d.dismiss());
  await page.keyboard.press("Escape");
  assert.equal(await page.inputValue("#edit textarea"),text);
  await page.locator('#edit [name="kind"][value="decision"] + span').click();
  await page.fill("#edit [name=decisionTime]","2025-01-02T10:30");
  await page.fill("#edit [name=decisionEvidence]","评审记录：2026/4/2，讨论“周计划”。");
  await disconnect();
  assert.match(await page.innerText("#editorConnection"),/暂存/);
  await connect();
  assert.equal(await page.inputValue("#edit textarea"),text);
  await page.waitForFunction(() => !checking);
  failVersion = 2;
  failState = 1;
  await page.evaluate(() => checkUpdates());
  await page.waitForSelector("#retryEditor");
  await page.waitForSelector("#edit");
  assert.equal(await page.inputValue("#edit textarea"),text);
  assert.equal(await filter.inputValue(),"周五");
  assert.match(await page.innerText(".sync-warning"),/恢复.*尚未提交/);
  assert.equal(await page.inputValue("#edit [name=decisionTime]"),"2025-01-02T10:30");
  assert.equal(await page.inputValue("#edit [name=decisionEvidence]"),"评审记录：2026/4/2，讨论“周计划”。");
  const storage = await page.evaluate(() => JSON.stringify([history.state, location.href, localStorage, sessionStorage]));
  for (const value of ["评审记录","周五","周六","临时安排",notes[1].id]) assert(!storage.includes(value));
  page.once("dialog", d => d.accept());
  await page.keyboard.press("Escape");
  await page.click(".entry");
  await page.click('aside [data-cmd^="edit "]');
  await page.fill("#edit textarea",text);
  await disconnect();
  await connect();
  assert.equal(await page.inputValue("#edit textarea"),text);
  assert.equal(await page.getAttribute("#edit","data-source"),notes[0].id);
  await disconnect();
  notes[0].revision++;
  await connect();
  assert.equal(await page.locator("#edit").count(),0);
  // A list search is optional context. Unsafe filters must not enter the
  // temporary editor, or cause an unrelated private edit to be discarded.
  for (const input of ["周五：2026.4.3 10:30","token:secret"]) {
    await filter.fill(input);
    await page.click("header .new");
    await page.fill("#edit textarea","本周安排：周五开会。");
    await disconnect();
    const safe = input.startsWith("周五") ? input : "";
    assert.equal(await page.evaluate(() => heldInput?.query),safe);
    await connect();
    assert.equal(await page.inputValue("#edit textarea"),"本周安排：周五开会。");
    assert.equal(await filter.inputValue(),safe);
    page.once("dialog", d => d.accept());
    await page.keyboard.press("Escape");
  }
  for (const input of ["密钥：临时","ＴＯＫＥＮ：ab","https://studio.invalid","123-4567-8910","abc:abc123","2026-02-31"]) {
    await page.click("header .new");
    await page.fill("#edit textarea",input);
    await disconnect();
    assert.equal(await page.evaluate(() => !!heldInput),false);
    await connect();
    assert.equal(await page.locator("#edit").count(),0);
  }
  await page.click("header .new");
  await page.fill("#edit textarea",text);
  await disconnect();
  await page.evaluate(() => dispatchEvent(new Event("pagehide")));
  assert.equal(await page.evaluate(() => !!heldInput),false);
  await connect();
  assert.equal(await page.locator("#edit").count(),0);
  for (const change of [{version:"second"},{graph_version:"next-graph"},{protection_epoch:"c".repeat(64)},
      {inspections:[]},{project:"new-space"},{user:"another"}]) {
    await create();
    await disconnect();
    Object.assign(state,change);
    await connect();
    assert.equal(await page.locator("#edit").count(),0);
    assert.match(await page.innerText("#notice"),/清除/);
  }
  await create("我的验证码是 123456");
  await disconnect();
  assert.match(await page.innerText("#editorConnection"),/清除/);
  await connect();
  assert.equal(await page.locator("#edit").count(),0);
  await create();
  await disconnect();
  await page.clock.fastForward(5100);
  assert.match(await page.innerText("#editorConnection"),/清除/);
  await connect();
  assert.equal(await page.locator("#edit").count(),0);
  await create();
  await disconnect();
  if (web) {
    session = "changed-session";
    await page.evaluate(() => dispatchEvent(new Event("online")));
    await page.waitForFunction(() => !token && !heldInput);
  } else {
    allowed = false;
    await connect();
    assert.match(await page.innerText("#notice"),/清除/);
  }
  assert.equal(await page.locator("#edit").count(),0);
  assert.deepEqual(writes,[]);
  assert.deepEqual(errors,[]);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({channel:"chrome"});
  try {
    for (const web of [true,false]) await exercise(browser, web);
    console.log("PASS web and local Studio editor recovery, access changes and narrow lookup navigation");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
