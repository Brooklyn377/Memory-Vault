"""Settings page, Servers: where models run. This server's CPU and GPU (the hardware switch and the host CPU speed) and the
list of external servers any model's card can pick. Each one has a number: how many models may work on it at the same
time (default 1). The API is in remote.py (the list), ui_hardware.py and ui_cpu.py (this server)."""

HTML = r"""
<style>
#srv input[type=radio]{width:20px;height:20px;padding:0;margin:0 8px 0 0;vertical-align:middle}
</style>
<div id="srv"></div>
<script>
(function(){
const GL={performance:"Performance (full speed)",powersave:"Power saver (lowest speed)",ondemand:"On demand (speeds up under load)",conservative:"Conservative (ramps up gently)",schedutil:"Scheduler-driven"};
const ghz=k=>(k/1e6).toFixed(2)+" GHz";
const root=h("div",{class:"card"},h("h3",{},"Servers"));
const notice=h("div",{});
const hostBox=h("div",{}),extBox=h("div",{});
const hostSum=h("summary",{},"This server"),extSum=h("summary",{},"External servers");
const modelsSec=h("details",{class:"sec"},h("summary",{},"Model files on this server"),window.modelsNode||h("div",{class:"mut"},"Not available"));   // moved here from its own Models card   // both fold, closed at first, with the numbers in the heading
let HW={backend:"cpu",gpus:[],vulkan:[],limits:{cpu:1,gpu:1},running:false};
async function postJ(path,body){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});const j=await r.json().catch(function(){return{}});return{ok:r.ok,detail:j.detail||"",data:j}}
// A number of models at the same time: below 1 is treated as 1, said in a popup that lets you carry on.
async function limitOk(v){const n=Number(v);if(Number.isFinite(n)&&n>=1&&Number.isInteger(n))return true;
 return await window.warnPop("Models at the same time",["Less than 1, or not a whole number: it is used as 1 (they take turns)."],"Save anyway","Cancel")}
// ---------- this server ----------
const cpuLimit=h("input",{type:"number",min:"1",style:"width:90px"}),gpuLimit=h("input",{type:"number",min:"1",style:"width:90px"});
const hwMsg=h("div",{class:"mut"}),gpuInfo=h("div",{class:"mut"}),gpuBtn=h("button",{class:"pri"},""),gpuLog=h("pre",{style:"white-space:pre-wrap;word-break:break-word;font:12px/1.4 ui-monospace,Menlo,Consolas,monospace;max-height:40vh;overflow:auto;display:none"});
let gpuTarget="";
const saveLimits=h("button",{class:"pri",onclick:async function(){
 if(!await limitOk(cpuLimit.value))return;if(HW.backend!=="cpu"&&!await limitOk(gpuLimit.value))return;
 let r=await postJ("/api/hardware/limit",{key:"cpu",n:cpuLimit.value});
 if(r.ok&&HW.backend!=="cpu")r=await postJ("/api/hardware/limit",{key:"gpu",n:gpuLimit.value});
 hwMsg.textContent=r.ok?"Saved.":r.detail;if(!r.ok)window.warnPop("Could not save",[r.detail])}},"Save");
function drawHost(){
 const gpu=HW.backend!=="cpu";gpuTarget=gpu?"cpu":"vulkan";
 cpuLimit.value=HW.limits.cpu;gpuLimit.value=HW.limits.gpu;
 hostSum.textContent="This server · CPU: "+HW.limits.cpu+" at a time"+(gpu?" · GPU: "+HW.limits.gpu+" at a time":"");
 gpuInfo.textContent=HW.gpus.length?"GPU in this container: "+(HW.vulkan.length?HW.vulkan.join(", "):HW.gpus.join(", ")):
  "No GPU in this container. To add one, run on the Proxmox host: install.sh --add-gpu <this container's ID>. It passes the GPU in; then set it up here.";
 gpuBtn.textContent=gpu?"Remove the GPU set-up (CPU only)":"Set up the GPU (Vulkan)";gpuBtn.style.display=gpu||HW.gpus.length?"":"none";
 hostBox.replaceChildren(
  h("div",{class:"mut"},"Models on this server's CPU or GPU work on that hardware. The number is how many may work at the same time (1: they take turns)."),
  h("div",{class:"fld"},h("label",{},"CPU: models at the same time"),cpuLimit),
  ...(gpu?[h("div",{class:"fld"},h("label",{},"GPU: models at the same time"),gpuLimit)]:[]),
  saveLimits,hwMsg,
  h("div",{style:"margin-top:12px"},gpuInfo,gpuBtn,gpuLog),
  cpuSpeed,modelsSec)}
async function loadHw(){try{HW=await api("/api/hardware");drawHost();if(HW.running)followHw()}catch(e){}}
async function followHw(){gpuLog.style.display="";hwMsg.textContent="Switching. Building llama.cpp takes a while; the model servers restart at the end.";
 while(true){await new Promise(function(r){setTimeout(r,3000)});
  try{const p=await api("/api/hardware/progress");gpuLog.textContent=p.log.join("\n");gpuLog.scrollTop=gpuLog.scrollHeight;
   if(!p.running){const t=p.log.join("\n");hwMsg.textContent=/^done:/m.test(t)?"Done.":"It did not go through; nothing was changed. Its output is below.";await loadHw();window.refreshServers&&window.refreshServers();return}}catch(e){}}}
gpuBtn.onclick=async function(){const gpu=gpuTarget==="vulkan";
 if(!await window.warnPop(gpu?"Set up the GPU?":"Remove the GPU set-up?",
  ["llama.cpp is rebuilt for "+(gpu?"Vulkan":"the CPU")+" (this takes a while), then the model servers here restart: a call running on them is cut off and done again.",
   gpu?"After that each model can be set to the CPU or the GPU on its own card. A model already set up keeps running on the GPU unless you change it.":"Every model then runs on the CPU, using this container's memory and cores.",
   "If the build fails, nothing is changed."],"Go on","Not now"))return;
 const r=await postJ("/api/hardware/switch",{to:gpuTarget});if(!r.ok){hwMsg.textContent=r.detail||"Could not start it";return}followHw()};
// CPU speed of the host (through the helper on the Proxmox host), collapsed
const cs={rs:h("input",{type:"radio",name:"cpumode"}),rf:h("input",{type:"radio",name:"cpumode"}),sg:h("select",{}),sf:h("select",{}),go:h("button",{class:"pri"},"Apply CPU setting"),st:h("div",{class:"mut"}),msg:h("div",{class:"mut"})};
let built=false;
function csSync(){cs.sg.disabled=!cs.rs.checked;cs.sf.disabled=!cs.rf.checked}
cs.rs.onchange=csSync;cs.rf.onchange=csSync;
cs.go.onclick=async function(){cs.msg.textContent="";const mode=cs.rf.checked?"speed":"state";
 const r=await postJ("/api/cpu/set",{mode:mode,value:mode==="speed"?Number(cs.sf.value):cs.sg.value});
 cs.msg.textContent=r.ok?"Applied.":(r.detail||"Could not apply");loadCpu()};
async function loadCpu(){const d=await api("/api/cpu");
 if(!d.ok){built=false;cs.st.textContent=d.why||"Not available";[cs.rs,cs.rf,cs.sg,cs.sf,cs.go].forEach(function(e){e.disabled=true});return}
 cs.st.textContent="Now: "+(GL[d.gov]||d.gov)+", average "+ghz(d.avg_khz)+" across "+d.cores+" cores, allowed "+ghz(d.min_khz)+" to "+ghz(d.max_khz);
 if(built)return;built=true;cs.rs.disabled=false;cs.rf.disabled=false;cs.go.disabled=false;
 cs.sg.replaceChildren(...d.governors.map(function(g){return h("option",{value:g},GL[g]||g)}));
 const n=d.freqs.length,turbo=n>1&&d.freqs[n-1]-d.freqs[n-2]<20000;
 cs.sf.replaceChildren(...d.freqs.map(function(k,i){return h("option",{value:k},ghz(k)+(turbo&&i===n-1?" + Turbo":turbo&&i===n-2?" (no Turbo)":""))}));
 cs.sg.value=d.gov;if(d.mode==="speed")cs.sf.value=d.max_khz;cs.rs.checked=d.mode==="state";cs.rf.checked=d.mode==="speed";csSync()}
const cpuSpeed=h("details",{class:"sec"},h("summary",{},"CPU speed (host)"),cs.st,
 h("div",{class:"fld"},h("label",{},cs.rs,"Power state"),cs.sg),h("div",{class:"fld"},h("label",{},cs.rf,"Fixed speed"),cs.sf),cs.go,cs.msg);
// ---------- external servers ----------
let SERVERS=[];
// The model files on that machine (through its runner): list, download from a link, delete.
function modelsBox(p){
 const list=h("div",{}),msg=h("div",{class:"mut"}),link=h("input",{type:"text",placeholder:"https://huggingface.co/.../model.gguf"});
 const gb=function(n){return (n/1073741824).toFixed(2)+" GB"};
 let timer=null;
 async function refresh(){clearTimeout(timer);
  try{const d=await api("/api/servers/models?id="+p.id);
   list.replaceChildren(
    ...d.downloads.map(function(x){const live=x.status==="running"||x.status==="starting";
     return h("div",{style:"margin:6px 0"},h("div",{},x.name+" · "+(live?(x.total?Math.round(x.done*100/x.total)+"% of "+gb(x.total):"starting"):x.status+(x.error?": "+x.error:""))),
      h("button",{onclick:async function(){await postJ("/api/servers/download/cancel",{id:p.id,name:x.name});refresh()}},live?"Cancel":"Clear"))}),
    ...d.models.map(function(m){return h("div",{style:"margin:6px 0"},h("div",{},m.name+" · "+gb(m.size)+(m.use.length?" · used by "+m.use.join(", "):"")),
      h("button",{onclick:async function(){
       const lines=m.use.length?["It is the model of: "+m.use.join(", ")+". They stop working until you pick another model."]:["It is not used by any model here."];
       if(!await window.warnPop("Delete "+m.name+" on "+p.name+"?",lines.concat(["The file is removed from that machine."]),"Delete","Keep it"))return;
       const r=await postJ("/api/servers/models/delete",{id:p.id,name:m.name});msg.textContent=r.ok?"Deleted.":r.detail;refresh()}},"Delete"))}),
    ...(d.models.length||d.downloads.length?[]:[h("div",{class:"mut"},"No model files on that machine yet.")]));
   if(d.downloads.some(function(x){return x.status==="running"||x.status==="starting"}))timer=setTimeout(refresh,2000)}
  catch(e){list.textContent=e.message}}
 async function download(confirmed){
  const r=await postJ("/api/servers/download",{id:p.id,url:link.value,confirmed:confirmed});
  if(r.ok){msg.textContent="Downloading on "+p.name+".";link.value="";refresh();return}
  if(r.detail.indexOf("third_party:")===0){
   if(await window.warnPop("This link is not on Hugging Face",["The file would be downloaded from "+r.detail.slice(12)+" onto "+p.name+". Only go on if you trust it."],"Download anyway","Cancel"))download(true);return}
  msg.textContent=r.detail;window.warnPop("Could not start the download",[r.detail])}
 // Plain content of the server's own dropdown (no dropdown of its own): the list is asked for when that one opens.
 const d=h("div",{},h("div",{style:"font-weight:600;margin-top:10px"},"Models on that machine"),list,
  h("div",{class:"fld"},h("label",{},"Download from a link (a .gguf file; it downloads on that machine)"),link),
  h("button",{class:"pri",onclick:function(){download(false)}},"Download"),msg);
 d.refresh=refresh;return d}
// llama.cpp on that machine: which build its runner uses, the newest one it can take, Update and Put back.
// Asked when the server's section opens; while an update runs it is asked again every 3 s.
function llamaBox(p){
 const line=h("div",{class:"mut"}),note=h("div",{class:"mut"}),bad=h("div",{style:"color:#ef4444;font-weight:600;margin:4px 0"}),btns=h("div",{});
 const d=h("div",{style:"margin-top:10px;display:none"},line,bad,note,btns);let L=null,timer=null;
 const b=function(x){return x||"unknown"};
 async function act(path,title,items,yes){
  if(!await window.warnPop(title,items,yes,"Cancel"))return;
  const r=await postJ(path,{id:p.id,tag:L.newest});if(!r.ok){note.textContent=r.detail;return}refresh(false)}
 function draw(){
  if(!L||!L.kind){d.style.display="none";return}   // a runner too old to say
  d.style.display="";btns.replaceChildren();bad.hidden=true;note.textContent="";
  if(L.error){line.textContent=L.error;return}
  line.textContent="llama.cpp on this machine: "+b(L.build)+" ("+L.backend+(L.kind==="container"?", container image":"")+")"+
   (L.newest?" · newest build"+(L.kind==="container"?" with an image":"")+": "+L.newest:L.newest_error?" · newest build: unknown ("+L.newest_error+")":"");
  if(L.busy){note.textContent="Updating: "+L.step;return}
  const r=L.result;
  if(r&&Date.now()/1000-r.id<900){   // what the last update or Put back did, for 15 minutes
   const t=r.error?r.error:!r.ok?"llama.cpp "+r.build+" is in use, but llama-server stopped while loading "+r.model+". Put back "+r.previous+" on the Servers card to go back."+
    ((r.log||[]).length?" llama-server said: "+r.log.slice(-3).filter(function(x){return String(x).trim()}).map(function(x){return String(x).slice(-200)}).join(" | "):""):"";
   if(t){bad.textContent=t;bad.hidden=false}else note.textContent="Done: llama.cpp "+r.build+" is in use on "+p.name+"."}
  if(L.available)btns.append(h("button",{onclick:function(){act("/api/servers/llama/update","Update llama.cpp on "+p.name+"?",
   ["Builds come out with every change to llama.cpp and are less tested than releases.",p.name+" switches from "+b(L.build)+" to "+L.newest+". A model running there restarts with it."],"Update")}},
   "Update to the newest build ("+L.newest+")"));
  else if(L.newest&&!note.textContent)note.textContent="This is the newest build.";
  if(L.previous)btns.append(h("button",{onclick:function(){act("/api/servers/llama/previous","Put back "+L.previous+" on "+p.name+"?",
   ["A model running there restarts with it."],"Put back")}},"Put back "+L.previous))}
 async function refresh(check){clearTimeout(timer);
  try{L=await api("/api/servers/llama?id="+encodeURIComponent(p.id)+(check?"&check=1":""));draw();if(L.busy)timer=setTimeout(function(){refresh(false)},3000)}
  catch(e){if(e){d.style.display="";line.textContent=e.message||String(e)}}}
 d.refresh=refresh;return d}
function field(l,el){return h("div",{class:"fld"},h("label",{},l),el)}
function serverForm(p,isNew){
 const name=h("input",{type:"text",maxlength:"60",placeholder:"a name, e.g. Gaming PC"});name.value=p.name||"";
 const url=h("input",{type:"text",placeholder:"http://192.168.1.50:8080"});url.value=p.url||"";
 const api_=h("select",{},h("option",{value:"llamacpp"},"llama.cpp server"),h("option",{value:"openai"},"Other OpenAI-compatible"));api_.value=p.api||"llamacpp";
 const key=h("input",{type:"password",autocomplete:"off",placeholder:p.key_set?"saved, type to replace":"optional"});
 const kc=h("input",{type:"checkbox"}),ack=h("input",{type:"checkbox"});ack.checked=!!p.ack;
 const run=h("input",{type:"text",placeholder:"http://192.168.1.50:8090 (optional)"});run.value=p.runner||"";
 const rk=h("input",{type:"password",autocomplete:"off",placeholder:p.runner_key_set?"saved, type to replace":"printed when you set up the runner"});
 const rc=h("input",{type:"checkbox"});
 const lim=h("input",{type:"number",min:"1",style:"width:90px"});lim.value=p.limit||1;
 const msg=h("div",{class:"mut"});
 const test=h("button",{onclick:async function(){msg.textContent="Testing...";
  const r=await postJ("/api/remote/test",{id:p.id||"",url:url.value,api:api_.value,key:key.value});
  msg.textContent=r.ok?"Server says: "+r.data.state+(r.data.models&&r.data.models.length?". Models it lists: "+r.data.models.join(", "):""):(r.detail||"Could not test")}},"Test connection");
 const save=h("button",{class:"pri",onclick:async function(){
  if(!await limitOk(lim.value))return;
  const r=await postJ("/api/servers/save",{id:p.id||"",name:name.value,url:url.value,api:api_.value,key:key.value,clear_key:kc.checked,ack:ack.checked,
   runner:run.value,runner_key:rk.value,runner_clear:rc.checked,limit:lim.value});
  if(!r.ok){msg.textContent=r.detail;window.warnPop("Could not save the server",[r.detail]);return}
  msg.textContent="Saved. Models that use it were updated.";await loadServers();window.refreshServers&&window.refreshServers()}},isNew?"Add":"Save");
 const del=h("button",{onclick:async function(){
  if(!await window.warnPop("Remove the server "+p.name+"?",["Models that use it keep their settings and keys, but no longer follow this list."],"Remove","Keep it"))return;
  const r=await postJ("/api/servers/delete",{id:p.id});if(!r.ok){msg.textContent=r.detail;return}
  await loadServers();window.refreshServers&&window.refreshServers()}},"Remove");
 const mb=isNew||!p.runner?null:modelsBox(p);
 const lb=isNew||!p.runner?null:llamaBox(p);
 const d=h("details",{class:"sec"},h("summary",{},isNew?"New server":p.name+" · "+p.url+" · "+p.limit+" at a time"),
  field("Name",name),field("Address",url),field("Type",api_),field("API key",key),field("Clear the saved key",kc),
  field("Server is outside my network: send my notes to it",ack),
  h("div",{class:"mut",style:"margin-top:10px"},"Model runner (optional): run model_runner.py on that machine, and each model's card sets its model, context, slots and flags (see the README)."),
  field("Runner address",run),field("Runner token",rk),field("Clear the saved token",rc),
  field("Models that may work on it at the same time",lim),
  mb,
  test,save,isNew?null:del,msg,lb);
 if(mb||lb)d.ontoggle=function(){if(d.open){if(mb)mb.refresh();if(lb)lb.refresh(true)}};
 d.open=isNew;return d}
async function loadServers(){try{const d=await api("/api/servers");SERVERS=d.servers;
 const add=h("button",{class:"pri",style:"margin-top:8px",onclick:function(){add.before(serverForm({},true))}},"Add server");
 notice.replaceChildren(...(d.notice&&d.notice.length?[h("div",{class:"mut",style:"border-left:3px solid var(--acc);padding-left:10px;margin:8px 0"},
  h("div",{style:"font-weight:600"},"The old presets were moved into this list:"),...d.notice.map(function(n){return h("div",{},n)}),
  h("button",{onclick:async function(){await postJ("/api/servers/notice/dismiss",{});loadServers()}},"OK"))]:[]));
 extSum.textContent="External servers · "+SERVERS.length;
 extBox.replaceChildren(h("div",{class:"mut"},"Another machine that runs a model. Pick it under Where it runs on a model's card."),
  ...SERVERS.map(function(p){return serverForm(p,false)}),
  add)}catch(e){}}
root.append(notice,h("details",{class:"sec"},hostSum,hostBox),h("details",{class:"sec"},extSum,extBox));$("#srv").replaceChildren(root);
loadHw();loadCpu();loadServers();setInterval(function(){if(!document.hidden)loadCpu().catch(function(){})},5000);
})();
</script>
"""
