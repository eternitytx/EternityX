// Synthetic Studio -> clipboard text -> popup. No live codes, storage or network.
"use strict";
const fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const assert = require("node:assert/strict");
const root = path.resolve(__dirname,"..");
const base = fs.existsSync(path.join(root,"src/chatgpt_extension")) ? path.join(root,"src") : root;
const read = f => fs.readFileSync(path.join(base,f),"utf8");
const fields = new Map();
function field(sel) {
  if(!fields.has(sel)) fields.set(sel,{value:"",checked:false,focus(){}});
  return fields.get(sel);
}
const listeners={},calls=[];
const context = vm.createContext({
  URL,
  document:{querySelector:field,addEventListener:(name,fn)=>{listeners[name]=fn;}},
  chrome:{
    storage:{local:{get:async()=>({origin:"https://prior.invalid"})}},
    tabs:{query:async()=>[{id:1,url:"https://chatgpt.com/c/demo"}]},
    runtime:{sendMessage:async msg=>{if(msg.op!=="status") calls.push(msg);return "ok";}},
    permissions:{request:async()=>true}
  }
});
const paste=text=>listeners.paste({preventDefault(){},clipboardData:{getData:()=>text}});
const origin="https://studio.invalid:888", pin="A_-"+"b".repeat(21);
const fixture=read("studio/settings.js").match(/const text = op === "bundle" \? (`[^`]+`)/);
assert(fixture);
const pair=vm.runInNewContext(fixture[1], {address:origin,value:pin});
const submit=()=>field("form").onsubmit({preventDefault(){}});
(async()=>{
  vm.runInContext(read("chatgpt_extension/popup.js"),context);
  paste(pair);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(field("#origin").value,origin);
  assert.equal(field("#pin").value,pin);
  await submit();
  assert.equal(calls.length,0);
  field("#consent").checked=true;
  await submit();
  assert.deepEqual(calls.map(m=>[m.op,m.origin,m.pin]),[["start",origin,pin]]);
  assert.equal(field("#pin").value,"");
  for(const text of [origin+"\n"+pin, "网址："+origin+"/，口令："+pin+"。", pair.replace("\n","\r\n")]){
    paste(text);
    assert.equal(field("#origin").value,origin);
    assert.equal(field("#pin").value,pin);
    assert(!field("#consent").checked);
  }
  for(const text of [pair+" "+pin,pair+" https://other.invalid",pair.replace("同步码","召回码"),
    pair.replace("https","http"),pair.replace("studio.invalid","user@studio.invalid"),
    pair.replace(origin,origin+"/chatgpt/mcp"),pair.replace(origin,origin+"/?x=1"),pair+"X"]){
    field("#consent").checked=true;
    paste(text);
    assert.equal(field("#pin").value,"");
    assert(!field("#consent").checked);
  }
  paste(origin); paste(pin); assert.equal(field("#pin").value,pin);
  field("#origin").oninput();assert.equal(field("#pin").value,"");
  assert.equal(calls.length,1);
  console.log("Studio copy, popup paste, consent gate, ambiguous input and manual fallback OK");
})().catch(e=>{console.error(e);process.exitCode=1;});
