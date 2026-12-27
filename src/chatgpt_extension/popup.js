const $ = q => document.querySelector(q);
const status = text => $("output").textContent = text;
let tab;
async function init() {
  [tab] = await chrome.tabs.query({active:true,currentWindow:true});
  const saved = await chrome.storage.local.get("origin");
  $("#origin").value = saved.origin || "";
  if (!/^https:\/\/chatgpt\.com\/c\/[\w-]+$/.test(tab.url||"") || tab.incognito) {
    $("button").disabled=true;
    return status("请先打开 ChatGPT 中已有独立地址的个人对话。");
  }
  const state = await chrome.runtime.sendMessage({op:"status",tab:tab.id});
  if(state) status(state);
}
$("form").onsubmit=async e=>{
  e.preventDefault();
  try {
    const url = new URL($("#origin").value.trim());
    const pin = $("#pin").value.trim();
    if(url.protocol!=="https:" || url.href!==url.origin+"/" || !/^[a-zA-Z0-9_-]{24}$/.test(pin))
      return status("请核对 HTTPS 地址和同步码。");
    if(!await chrome.permissions.request({origins:["https://"+url.hostname+"/*"]})) return status("未授予服务器访问权限。");
    const result=await chrome.runtime.sendMessage({op:"start",tab:tab.id,url:tab.url,origin:url.origin,pin});
    $("#pin").value="";
    status(result);
  } catch { status("接入失败，请检查权限及服务器地址。"); }
};
$("#stop").onclick=async()=>status(await chrome.runtime.sendMessage({op:"stop",tab:tab.id}));
init().catch(()=>status("无法访问当前标签页。"));
