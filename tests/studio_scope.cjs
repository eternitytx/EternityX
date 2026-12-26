// Studio query and edit payloads. Keep all requests in a synthetic browser context.
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright");

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    args: ["--disable-background-networking"],
  });
  try {
    const p = await browser.newPage({viewport:{width:1100,height:760}, serviceWorkers:"block", reducedMotion:"reduce"});
    p.setDefaultTimeout(4000);
    const origin = "https://studio.invalid", errors = [], requests = [], writes = [];
    const scope = {topic:"预算管理",branch:"main"};
    const note = {
      id:"a".repeat(32),title:"评审决定",body:"决定采用双栏。",owner:"demo",client:"Studio",
      scope:"private",kind:"decision",revision:1,status:"active",related:[],
      occurred_at:"2025-01-02T11:00:00Z",evidence:"设计小组评审",
      updated:"2025-03-02T13:30:00Z",record:{...scope,stage:"proposed",certainty:"reported",evidence:"项目纪要"},
    };
    const state = {user:note.owner, project:"demo",version:"version-1",protection_epoch:"a".repeat(64),
      clients:[],calls:[],notes:[note],prefs:{theme:"b",mode:"light",view:1}};
    p.on("pageerror",e=>errors.push(e.message));
    await p.route("**/*",route=>{
      const req=route.request(), u=new URL(req.url()), file=u.pathname;
      if(u.origin!==origin) return route.abort();
      if(/^\/(?:[\w.-]+\.(?:css|js))?$/.test(file))
        return route.fulfill({path:path.join(__dirname,"../src/studio",file==="/"?"index.html":file)});
      const reply=json=>route.fulfill({json});
      if(file==="/studio/session") return reply({session:"fixture"});
      if(file==="/studio/version") return reply({version:state.version,protection_epoch:state.protection_epoch});
      if(file==="/studio/state") return reply(state);
      if(file==="/studio/caretaker") return reply({automation:{cloud:false}});
      if(file==="/studio/ask"){
        requests.push(req.postDataJSON());
        return reply({answer:"示例",sources:[],steps:[],needs_review:true});
      }
      if(file==="/studio/memories"){
        writes.push(req.postDataJSON());
        return reply({...note,revision:2});
      }
      return reply({});
    });
    await p.goto(origin+"/#chat");
    const field = p.locator('[name="query"]'), project = p.locator('[name="askScope"]');
    const projectValue=JSON.stringify([scope.topic,scope.branch]);
    await p.locator('[data-d="example"]').last().click();
    assert.equal(await field.inputValue(),"【填写主题】还有哪些待办？");
    await project.selectOption(projectValue);
    assert.equal(await field.inputValue(),"还有哪些待办？");
    assert.equal(await project.evaluate(el=>getComputedStyle(el).paddingInlineEnd),"32px");
    await project.selectOption("");
    assert.equal(await field.inputValue(),"【填写主题】还有哪些待办？");
    await field.fill("");
    await project.selectOption(projectValue);
    await p.locator('[data-d="example"]').first().click();
    await p.locator('[data-form="ask"] button.primary').click();
    await p.locator(".dk-talk article").waitFor();
    assert.deepEqual(requests,[{...scope,query:"最近有哪些决定？"}]);
    assert.match(await p.locator(".dk-prompt").innerText(),/预算管理 · main/);

    await p.goto(origin+"/#list");
    await p.locator(".entry").first().click();
    await p.locator('aside [data-cmd^="edit "]').first().click();
    const edit=p.locator("#edit"), save=edit.locator("button.primary[type=submit]");
    assert.equal(await edit.locator('[name="decisionEvidence"]').inputValue(),note.evidence);
    await edit.locator("[name=body]").fill("决定采用三栏。");
    const confirmation=p.waitForEvent("dialog");
    const submit=save.click();
    const dialog=await confirmation;
    await dialog.dismiss();
    await submit;
    assert.match(dialog.message(),/沿用/);
    assert.deepEqual(writes,[]);
    await edit.locator("[name=decisionTime]").fill("");
    await edit.locator("[name=decisionEvidence]").fill("");
    await save.click();
    await edit.waitFor({state:"hidden"});
    assert.equal(writes.length,1);
    assert.deepEqual(writes[0].decision,{});
    assert.equal(writes[0].record.evidence,"项目纪要");
    assert.deepEqual(errors,[]);
    console.log("Studio scoped questions, original context and explicit field clearing passed.");
  } finally {
    await browser.close();
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
