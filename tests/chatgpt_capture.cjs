// Isolated DOM regression. No ChatGPT network, profile, or browser credentials.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const root=path.join(__dirname,"..");
const source=require("node:fs").existsSync(path.join(root,"src/chatgpt_extension")) ? path.join(root,"src") : root;
const {chromium} = require("playwright");
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    args: ["--disable-background-networking", "--disable-sync"]
  });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(3000);
    await page.route("**/*", route=>route.abort());
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    await page.route("https://test.invalid/", route=>route.fulfill({contentType:"text/html; charset=utf-8",body:`<div id="thread"><div data-message-author-role="user">我喜欢旧资料。</div></div>
      <div data-composer-body><div data-composer-input>
      <div contenteditable="true" data-composer-markdown role="textbox"></div></div>
      <button data-composer-primary-action aria-label="发送">发送</button></div>`}));
    await page.goto("https://test.invalid/");
    await page.evaluate(() => {
      const thread = document.querySelector("#thread");
      window.deliveries = [];
      window.chrome.runtime = {
        id:"demo", onMessage:{addListener(fn){window.onEnable = fn;}},
        async sendMessage(m){ if(m.op==="turn") deliveries.push(m.data); return "ok"; }
      };
      window.render = text => {
        const turn = document.createElement("div");
        turn.dataset.turnKey = "turn-"+thread.children.length;
        turn.innerHTML = '<div data-turn-transcript><div data-transcript-key><div class="group/user-message"><div class="bg-user-message"></div></div></div></div>';
        thread.append(turn);
        queueMicrotask(()=>turn.querySelector(".bg-user-message").textContent=text);
      };
      function deliver() {
        const el = document.querySelector('[role="textbox"]');
        render(el.innerText);
        el.textContent = "";
      }
      document.querySelector("button").onclick = deliver;
      document.querySelector('[role="textbox"]').onkeydown = e=>{
        if(e.key==="Enter"){e.preventDefault();deliver();}
      };
    });
    await page.addScriptTag({path:path.join(source,"chatgpt_extension/capture.js")});
    await page.evaluate(()=>onEnable({op:"enable",session:"example"},{id:"demo"},()=>{}));
    const input=page.getByRole("textbox");
    await input.fill("不要记忆，我喜欢浅蓝色。"); await input.press("Enter");
    const example="蓝帆验收演示的标签默认使用海蓝色。";
    await input.fill(example); await input.press("Enter");
    const clickText="我决定用浅绿标记测试卡。";
    await input.fill(clickText); await page.getByRole("button",{name:"发送"}).click();
    await page.evaluate(() => {
      const script = document.createElement("textarea");
      script.id="prompt-textarea"; document.body.append(script);
      document.querySelector("[data-composer-body]").remove();
      script.onkeydown=e=>{
        e.preventDefault();
        const node = document.createElement("div");
        node.dataset.messageAuthorRole=script.value.includes("回复")?"assistant":"user";
        node.textContent=script.value;
        document.querySelector("#thread").append(node);
      };
    });
    const old=page.locator("#prompt-textarea");
    for(const text of ["我喜欢测试回复。","请记住，测试标签使用黑色。"]){
      await old.fill(text); await old.press("Enter");
    }
    assert.deepEqual(errors,[]);
    assert.deepEqual(await page.evaluate(()=>deliveries.map(d=>[d.sequence,d.text])),
      [[1,example],[2,clickText],[3,"请记住，测试标签使用黑色。"]]);
    console.log("Capture OK: both composers, Enter and button, delayed text, opt-out and reply excluded");
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
