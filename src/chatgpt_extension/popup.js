"use strict";
const $ = q => document.querySelector(q);
const status = text => $("output").textContent = text;
const address = $("#origin"), code = $("#pin"), consent = $("#consent");
let blocked = false, tab, ready = false, busy = false, edited = false;
const validCode = text => /^[a-zA-Z0-9_-]{24}$/.test(text);

function studioOrigin(text) {
  // Accept only a bare HTTPS origin. Never send a code to a URL embedded in another URL.
  if (!/^https:\/\/(?:[a-z0-9.-]+|\[[a-f0-9:]+\])(?::[0-9]{1,5})?\/?$/i.test(text)) return "";
  try {
    const url = new URL(text);
    if (!url.hostname || url.hostname.endsWith(".") || url.port === "0") return "";
    return url.origin;
  } catch { return ""; }
}

function parsePair(text) {
  if (text.length > 2048 || /召回码|\bmcp\b|[\u200b-\u200f\u202a-\u202e\u2066-\u2069]/i.test(text)) return null;
  const urls = text.match(/[a-z][a-z0-9+.-]*:\/\//gi) || [];
  if (urls.length !== 1) return null;
  const hit = /(?:^|[\s：:（(，,；;「【])((?:https):\/\/[^\s，,；;。)）」】]+)/i.exec(text);
  const origin = hit && studioOrigin(hit[1]);
  if (!origin) return null;
  const rest = text.replace(hit[1]," ");
  const matches = rest.match(/(?<![a-zA-Z0-9_+\/=.-])[a-zA-Z0-9_-]{24}(?![a-zA-Z0-9_+\/=.-])/g);
  if (matches?.length !== 1) return null;
  const pin = matches[0];
  // Free-form text needs a pairing label. Two plain values also work in either order.
  if (!/(?:同步码|配对码|口令|\bpin\b|\bpairing code\b)\s*[:：]?\s*$/i.test(rest.slice(0,rest.indexOf(pin))) &&
      !/^[\s,，;；。]*$/.test(rest.replace(pin,""))) return null;
  return {origin,pin};
}

function changed() {
  if (blocked) return;
  edited = true;
  consent.checked = false;
  status("请核对 EternityX Memory 地址，再确认开启。");
}
address.oninput = () => { code.value = ""; changed(); };
code.oninput = changed;

// Only a user's paste inside the popup can supply text. No clipboard-read permission.
document.addEventListener("paste", event => {
  event.preventDefault();
  if (busy || blocked) return;
  const text = event.clipboardData?.getData("text/plain").trim() || "";
  if (!text) return;
  const pair = parsePair(text);
  changed();
  if (pair) {
    address.value = pair.origin;
    code.value = pair.pin;
    status("已填入两项，请核对服务器后勾选同意。");
  } else if (validCode(text)) {
    code.value = text;
  } else if (studioOrigin(text)) {
    const origin = studioOrigin(text);
    if (origin !== studioOrigin(address.value.trim())) code.value = "";
    address.value = origin;
    code.focus();
  } else {
    code.value = "";
    status("请从 EternityX Memory 复制一组配对信息，或分别粘贴 HTTPS 地址和同步码。");
  }
});

function block(reason) {
  blocked = true;
  code.value = "";
  consent.checked = false;
  $("fieldset").disabled = true;
  status(reason);
}
async function init() {
  [tab] = await chrome.tabs.query({active:true,currentWindow:true});
  if (!/^https:\/\/chatgpt\.com\/c\/[\w-]+$/.test(tab?.url || "") || tab.incognito)
    return block("请先切到已有消息的 ChatGPT 个人对话，再打开扩展。首页、共享页和无痕窗口无法开启。");
  const saved = await chrome.storage.local.get("origin");
  if (!edited) address.value = saved.origin || "";
  const state = await chrome.runtime.sendMessage({op:"status",tab:tab.id});
  ready = true;
  $("#stop").disabled = false;
  $("#start").disabled = false;
  if (state && !edited) status(state);
}

$("form").onsubmit = async event => {
  event.preventDefault();
  if (!ready || busy || !consent.checked) return;
  const origin = studioOrigin(address.value.trim()), pin = code.value.trim();
  if (!origin || !validCode(pin)) return status("请核对 HTTPS 地址和 24 位同步码。");
  if (origin !== address.value.trim().replace(/\/$/,"")) {
    address.value = origin;
    changed();
    return;
  }
  busy = true;
  $("fieldset").disabled = true;
  try {
    const host = new URL(origin).hostname;
    if (!await chrome.permissions.request({origins:["https://"+host+"/*"]}))
      return status("未授予服务器访问权限。");
    const result = await chrome.runtime.sendMessage({op:"start",tab:tab.id,url:tab.url,origin,pin});
    code.value = "";
    consent.checked = false;
    status(result);
  } catch { status("接入失败，请检查权限及服务器地址。"); }
  finally { busy = false; $("fieldset").disabled = false; }
};
$("#stop").onclick = async () => {
  if (ready && !busy) status(await chrome.runtime.sendMessage({op:"stop",tab:tab.id}));
};
init().catch(()=>block("无法访问当前标签页。请切回目标对话后重开扩展。"));
