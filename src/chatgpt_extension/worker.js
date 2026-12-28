// The isolated page script never receives any bearer or pairing secret.
const id = tab => "grant-"+tab;
const get = async tab => (await chrome.storage.session.get(id(tab)))[id(tab)];
const put = (tab,data) => chrome.storage.session.set({[id(tab)]:data});
async function stop(tab) {
  const prior=await get(tab);
  await chrome.storage.session.remove(id(tab));
  if(prior) await chrome.tabs.sendMessage(tab,{op:"disable",session:prior.session},{documentId:prior.doc}).catch(()=>{});
  await chrome.action.setBadgeText({tabId:tab,text:""}).catch(()=>{});
  return "已停止本机采集，可在 EternityX Memory 撤销关联授权。";
}
chrome.tabs.onRemoved.addListener(tab=>stop(tab));
chrome.tabs.onUpdated.addListener((tab,info)=>{
  if(info.status==="loading" || info.url) stop(tab);
});
async function send(origin,endpoint,data,token) {
  const headers={"Content-Type":"application/json"};
  if(token) headers.Authorization="Bearer "+token;
  const r=await fetch(origin+"/chatgpt/"+endpoint,{method:"POST",body:JSON.stringify(data),headers,
    credentials:"omit",cache:"no-store",redirect:"error",referrerPolicy:"no-referrer",signal:AbortSignal.timeout(10000)});
  if(r.status===429 || r.status>=500) throw Error("retry");
  return r.ok?await r.json():null;
}
async function route(m,s) {
  if(s.id!==chrome.runtime.id) return;
  if(s.url===chrome.runtime.getURL("popup.html") && !s.tab) {
    if(m.op==="status") return (await get(m.tab))?.status || "当前对话未开启同步。";
    if(m.op==="stop") return stop(m.tab);
    if(m.op!=="start") return;
    const tab=await chrome.tabs.get(m.tab);
    if(!tab.active || tab.incognito || tab.url!==m.url || !/^https:\/\/chatgpt\.com\/c\/[\w-]+$/.test(tab.url)) return "请重新选择个人对话。";
    if(await get(m.tab)) return "本对话已连接，请先停止。";
    const [frame]=await chrome.scripting.executeScript({target:{tabId:m.tab},files:["capture.js"]});
    const data=await send(m.origin,"pair",{pin:m.pin,consent:true});
    if(!data?.token) return "同步码无效、授权已暂停或已过期。";
    if((await chrome.tabs.get(m.tab)).url!==tab.url) return "页面已变化，请重新授权。";
    const status="同步已开启，只处理本页之后发送的符合条件的短句。";
    const session=crypto.randomUUID();
    await put(m.tab,{origin:m.origin,url:tab.url,doc:frame.documentId,session,
      token:data.token,offset:data.now-Math.floor(Date.now()/1000),status});
    await chrome.tabs.sendMessage(m.tab,{op:"enable",session},{documentId:frame.documentId});
    await chrome.storage.local.set({origin:m.origin});
    await chrome.action.setBadgeText({tabId:m.tab,text:"ON"});
    return status;
  }
  const tab=s.tab?.id;
  if(!tab || s.frameId!==0 || s.origin!=="https://chatgpt.com") return;
  const g=await get(tab);
  if(!g || s.documentId!==g.doc || s.url!==g.url || m.session!==g.session) return "stop";
  if(m.op==="stop") { await stop(tab); return "stop"; }
  if(m.op!=="turn" || (await chrome.tabs.get(tab)).url!==g.url) return "stop";
  const consent=await send(g.origin,"check",{},g.token);
  if(!consent?.enabled || (await get(tab))?.session!==m.session || (await chrome.tabs.get(tab)).url!==g.url) {
    await stop(tab);return "stop";
  }
  const r=await send(g.origin,"turn",{...m.data,sent:m.data.sent+g.offset},g.token);
  if(!r || r.sequence!==m.data.sequence) { await stop(tab); return "stop"; }
  if((await get(tab))?.session!==m.session) return "stop";
  g.status="已核对第 "+r.sequence+" 条候选，最近一次"+(r.accepted?"已进入审核。":"未采纳。");
  await put(tab,g);
  return "ok";
}
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  route(m,s).then(reply,()=>reply(m.op==="turn"?"retry":"无法连接服务，请检查服务器及网络。"));
  return true;
});
