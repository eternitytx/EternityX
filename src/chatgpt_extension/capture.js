(() => {
  if(globalThis.etxmBound) return;
  globalThis.etxmBound=true;
  let session="", link="", seq=0, pending=[], busy=false, candidate=null;
  const sensitive=/(?:https?:|www\.|@|[\\\/]|\d{7}|[A-Za-z0-9_+=-]{25}|\b(?:password|token|secret|credentials?|authorization|cookie|bearer|private|local.only|api.key|confidential)\b|密码|口令|凭证|私钥|密钥|令牌|验证码|地址|身份证|银行卡|电话|手机号|私密|隐私|机密|仅限|本地处理|本机处理|不外发|禁止|不要|不准|不许|无需|别记|不记|勿记|不留|不存|跳过|不希望|不给|do not|don['’]t|never|forget|off the record|不要记|别存|不必|不需|不允许|不准|不要|只在本|仅在本|保密|机密|保留在|只限|请勿|停止|拒绝|关闭|取消|别再|不留痕|不外传|不上传|不同步|不保存|不录入|不记录|不学习|不采集|临时聊天|temporary chat)/i;
  const marker=/(?:记住|记下|偏好|我喜欢|我习惯|我通常|我希望|我决定|我要求|以后|今后|从现在起|默认|统一使用|请记|\b(?:remember|i prefer|my preference|i usually|from now on|i decided)\b)/i;
  const send = (op,data)=>chrome.runtime.sendMessage({op,session,data});
  function stop(){
    if(session) send("stop").catch(()=>{});
    session=""; candidate=null; pending=[];
  }
  function active(){
    if(session && location.href!==link) stop();
    return !!session;
  }
  chrome.runtime.onMessage.addListener((m,s,reply)=>{
    if(s.id===chrome.runtime.id && m.op==="disable" && m.session===session){
      session=""; candidate=null; pending=[]; reply(true);return;
    }
    if(s.id===chrome.runtime.id && m.op==="enable"){
      session=m.session; link=location.href; seq=0; pending=[]; candidate=null; reply(true);
    }
  });
  async function flush(){
    if(busy) return;
    busy=true;
    const current=session;
    try {
      while(active() && session===current && pending.length){
        if(Date.now()/1000-pending[0].sent>240){ stop(); break; }
        const r=await send("turn",pending[0]).catch(()=>"retry");
        if(session!==current) break;
        if(r==="stop" || !r){ stop(); break; }
        if(r==="ok") pending.shift();
        else await new Promise(resolve=>setTimeout(resolve,5000));
      }
    } finally { busy=false; }
  }
  function prepare(event){
    if(!event.isTrusted || !active() || document.hidden || !document.hasFocus()) return;
    const input=document.querySelector("#prompt-textarea");
    if(!input) return;
    if(event.type==="keydown"){
      if(event.key!=="Enter" || event.shiftKey || event.isComposing || !input.contains(event.target)) return;
    } else if(!event.target.closest('button[data-testid="send-button"],button#composer-submit-button')) return;
    candidate=null;
    const text=(input.value||input.innerText||"").trim();
    const normalized=text.normalize("NFKC");
    if(text.length<2 || text.length>220 || /[\r\n\u200b-\u200f]/.test(text) ||
       sensitive.test(normalized) || sensitive.test(normalized.replace(/\s/g,"")) || !marker.test(normalized)) return;
    candidate={text,at:Date.now()};
  }
  document.addEventListener("keydown",prepare,true);
  document.addEventListener("click",prepare,true);
  addEventListener("pagehide",stop);
  addEventListener("popstate",stop);
  new MutationObserver(changes=>{
    if(!active() || !candidate) return;
    if(Date.now()-candidate.at>15000){ candidate=null; return; }
    const selector='[data-message-author-role="user"]';
    for(const c of changes) for(const node of c.addedNodes){
      if(node.nodeType!==1) continue;
      const match=node.matches(selector)?node:node.querySelector(selector);
      if(!match || match.innerText.trim()!==candidate.text) continue;
      if(pending.length>=8){stop();return;}
      pending.push({text:candidate.text,sent:Math.floor(candidate.at/1000),sequence:++seq,
        id:crypto.randomUUID().replaceAll("-","")});
      candidate=null; flush(); return;
    }
  }).observe(document.body,{childList:true,subtree:true});
})();
