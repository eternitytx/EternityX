// Synthetic Studio pages only. Every request, including local ones, is intercepted.
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright");

async function exercise(browser, web) {
  const origin = web ? "https://studio.invalid" : "http://localhost:7890";
  const page = await browser.newPage({serviceWorkers:"block"});
  page.setDefaultTimeout(5500);
  await page.clock.install();
  if (!web) await page.addInitScript(() => sessionStorage.setItem("eternityx-session", "synthetic"));
  const state = {user:"editor", project:"test", version:"v1", graph_version:"graph",
    prefs:{view:1}, calls:[], clients:[], notes:[
      {id:"b".repeat(32), revision:1, owner:"editor", scope:"private", status:"active",
        kind:"fact", title:"Note", body:"Example", client:"Studio", related:[], updated:"2026-01-01T00:00:00Z"}
    ]};
  let failures = 0, writes = 0, authorized = true;
  const errors = [], leaks = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (/^\/(?:[\w.-]+\.(?:css|js))?$/.test(url.pathname))
      return route.fulfill({path:path.join(__dirname,"../src/studio",url.pathname === "/" ? "index.html" : url.pathname)});
    const endpoint = web ? url.pathname : url.pathname.replace(/^\/v1/,"");
    const reply = (json, status = 200) => route.fulfill({json, status});
    if (/Atelier|Fahrt|Café|private-filter/.test(decodeURIComponent(request.url()) + request.postData()))
      leaks.push(endpoint);
    if (endpoint === "/studio/session") return reply({session:authorized ? "synthetic" : "other"});
    if (endpoint === "/capabilities") return reply({private:authorized, access:"studio", member:state.user, project:state.project});
    if (endpoint === "/studio/version") return failures-- > 0 ? reply({},503) : reply({version:state.version});
    if (endpoint === "/studio/state") return reply(state);
    if (endpoint.endsWith("/memories") && request.method() === "POST") {
      writes++;
      return reply({detail:"Conflict"},409);
    }
    return reply({});
  });
  await page.goto(origin + "/#list");
  const title = "Atelier 📐 — 計画 87.5％";
  const text = "Fahrt 👩🏽‍🔧 + こんにちは + 함께 + Привет + مرحبا\n  internationalization — 2026/4/3 10:30 · 12345件 · €15000";
  const evidence = "Café / 50% → 92.25% ✓";
  const create = async () => {
    await page.click("header .new");
    await page.fill("#edit [name=title]", title);
    await page.fill("#edit textarea", text);
  };
  const offline = async expected => {
    await page.evaluate(() => dispatchEvent(new Event("offline")));
    assert.equal(await page.locator("#edit").count(),0);
    assert.equal(await page.evaluate(() => !!heldInput),expected);
  };
  const reconnect = async expected => {
    await page.evaluate(() => dispatchEvent(new Event("online")));
    await page.waitForFunction(() => store && !reconnectingEditor);
    assert.equal(await page.locator("#edit").count(),Number(expected));
  };
  const verify = async () => {
    assert.equal(await page.inputValue("#edit [name=title]"),title);
    assert.equal(await page.inputValue("#edit textarea"),text);
    assert.equal(await page.inputValue("#edit [name=decisionEvidence]"),evidence);
    assert.equal(await page.inputValue('[data-field-action="filter"]'),"");
    assert.match(await page.innerText("#edit"),/恢复.*尚未提交/);
    assert.equal(await page.evaluate(() => !!heldInput),false);
  };
  await page.fill('[data-field-action="filter"]',"token:private-filter");
  await create();
  await page.locator('#edit [name=kind][value=decision] + span').click();
  await page.fill("#edit [name=decisionEvidence]",evidence);
  await offline(true);
  assert.equal(await page.evaluate(() => heldInput.query),"");
  await reconnect(true);
  await verify();
  await page.waitForFunction(() => !checking);
  failures = 1;
  await page.evaluate(() => checkUpdates());
  await page.waitForSelector("#retryEditor");
  await page.waitForSelector("#edit");
  await verify();
  const stored = await page.evaluate(() => JSON.stringify([location.href,history.state,localStorage,sessionStorage]));
  assert.doesNotMatch(stored,/Atelier|Fahrt|Café|private-filter/);
  assert.deepEqual(leaks,[]);
  assert.equal(writes,0);

  const risky = ["口 令", "ＴＯＫＥＮ：abc", "密码", "验证码", "abc:abc123", "/tmp/test",
    "secret=value", "a@example.invalid", "https://example.invalid", "123-4567-8910", "2026-02-31", "123456"];
  assert(await page.evaluate(values => values.every(riskyDraftText), risky));
  await page.fill("#edit [name=decisionEvidence]","密钥：临时");
  await offline(false);
  await reconnect(false);
  await create();
  await page.evaluate(() => {
    const field = document.querySelector("#edit textarea");
    field.replaceWith(field.cloneNode(true));
  });
  await offline(false);
  await reconnect(false);
  await create();
  await offline(true);
  await page.evaluate(() => {
    Object.defineProperty(document,"hidden",{configurable:true,value:true});
    document.dispatchEvent(new Event("visibilitychange"));
    delete document.hidden;
  });
  await reconnect(false);
  await create();
  await offline(true);
  await page.clock.fastForward(5100);
  await reconnect(false);
  await create();
  await offline(true);
  state.version = "v2";
  await reconnect(false);
  assert.equal(writes,0);

  // A rejected write is still a write. Its enabled buttons cannot re-arm recovery.
  await page.click("header .new");
  await page.fill("#edit [name=title]","Write test");
  await page.fill("#edit textarea","Synthetic conflict");
  await page.click('#edit [data-cmd="status draft"]');
  await page.waitForFunction(() => document.querySelector("#modal .err")?.textContent === "Conflict" &&
    !document.querySelector("#edit button:disabled"));
  await offline(false);
  await reconnect(false);
  assert.equal(writes,1);
  await create();
  await offline(true);
  authorized = false;
  await page.evaluate(() => dispatchEvent(new Event("online")));
  await page.waitForFunction(() => !heldInput && (!token || store));
  assert.equal(await page.locator("#edit").count(),0);
  assert.equal(writes,1);
  assert.deepEqual(leaks,[]);
  assert.deepEqual(errors,[]);
  await page.close();
}

module.exports = exercise;
if (require.main === module) (async () => {
  const browser = await chromium.launch({channel:"chrome"});
  try {
    for (const web of [true,false]) await exercise(browser,web);
    console.log("PASS private editor recovery, hidden/expired holds, changes to access and rejected writes");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
