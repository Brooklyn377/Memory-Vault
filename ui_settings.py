"""Settings page: token limits, temperature and per-model options. Reads and writes settings.json."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import settings
import ui_extra

EFFORT = ("low", "medium", "high")


def capname(m, v):
    try:
        import remote
        r = remote.raw(m)
        return r["model"] if remote.enabled(m) and r.get("model") else v["model_file"]
    except Exception:
        return v["model_file"]


def caps(model_file):
    n = model_file.lower()
    return {"thinking": "qwen3" in n, "reasoning_effort": "gpt-oss" in n, "thinking_budget": "seed-oss" in n}


# key: (hard lowest, hard highest, kind, usual lowest, usual highest). A hard limit (None: none) is a value that
# cannot work, such as a probability above 1; outside the usual range a value is saved with a warning.
RANGES = {"top_p": (0, 1, "float", 0, 1), "top_k": (0, None, "int", 0, 1000), "min_p": (0, 1, "float", 0, 1),
          "typical_p": (0, 1, "float", 0, 1), "repeat_penalty": (0, None, "float", 0.5, 2),
          "repeat_last_n": (-1, None, "int", -1, 65536), "presence_penalty": (None, None, "float", -2, 2),
          "frequency_penalty": (None, None, "float", -2, 2), "mirostat": (0, 2, "int", 0, 2),
          "mirostat_tau": (0, None, "float", 0, 20), "mirostat_eta": (0, None, "float", 0, 1),
          "seed": (-1, 2147483647, "int", -1, 2147483647), "dry_multiplier": (0, None, "float", 0, 5),
          "dry_base": (0, None, "float", 1, 4), "dry_allowed_length": (0, None, "int", 1, 100),
          "xtc_probability": (0, 1, "float", 0, 1), "xtc_threshold": (0, 1, "float", 0, 0.5)}


def bounded(name, x, old, hard_lo, hard_hi, lo, hi, warn):
    """Never refuses: a changed x outside what can work (the hard limits) or outside the usual range adds a warning."""
    if x == old:
        return
    if (hard_lo is not None and x < hard_lo) or (hard_hi is not None and x > hard_hi):
        warn.append(f"{name}: {x:g} is outside what it can be (" + (f"{hard_lo:g} to {hard_hi:g}" if hard_lo is not None and hard_hi is not None
                    else f"at least {hard_lo:g}" if hard_lo is not None else f"at most {hard_hi:g}") + "); the model server may refuse or clamp it.")
    elif not lo <= x <= hi:
        warn.append(f"{name}: {x:g} is outside the usual {lo:g} to {hi:g}.")


def check_sampling(d, old=None, warn=None):
    out, old, warn = {}, old or {}, [] if warn is None else warn
    for k, v in (d or {}).items():
        if k not in RANGES:
            raise ValueError("unknown setting " + str(k))
        if v is None or str(v).strip() == "":
            continue
        hard_lo, hard_hi, kind, lo, hi = RANGES[k]
        x = float(v)
        bounded(k, x, old.get(k), hard_lo, hard_hi, lo, hi, warn)
        out[k] = int(x) if kind == "int" else x
    return out


def apply(model, data, ctx=None, dry=False):
    """Check and save one model's settings. Returns (all model settings with this change, warnings)."""
    new, warn = settings.load(), []
    cur = new[model]
    t = float(data.get("temperature", cur["temperature"]))
    bounded("temperature", t, cur["temperature"], 0, None, 0, 2, warn)
    cur["temperature"] = t
    for k, v in (data.get("max_tokens") or {}).items():
        if k not in cur["max_tokens"]:
            raise ValueError("unknown limit " + str(k))
        v = int(v)
        lim = ctx or cur["context"]
        if v < 1:
            warn.append(f"{k.capitalize()} max tokens ({v:,}) is below 1; replies will be empty or refused.")
        elif v > lim:
            warn.append(f"{k.capitalize()} max tokens ({v:,}) is more than the {lim:,} context; such a reply is cut off.")
        elif v < 256 and v != cur["max_tokens"][k]:
            warn.append(f"{k.capitalize()} max tokens ({v:,}) is below the usual 256; most replies will be cut off.")
        cur["max_tokens"][k] = v
    c = caps(capname(model, cur))
    if "thinking" in data and c["thinking"]:
        cur["thinking"] = bool(data["thinking"])
    if "reasoning_effort" in data and c["reasoning_effort"]:
        if data["reasoning_effort"] not in EFFORT:
            raise ValueError("effort must be low, medium or high")
        cur["reasoning_effort"] = data["reasoning_effort"]
    if "thinking_budget" in data and c["thinking_budget"]:
        tbv = str(data["thinking_budget"]).strip()
        if tbv == "":
            cur.pop("thinking_budget", None)
        else:
            tbn = int(float(tbv))
            if tbn < -1 and tbn != cur.get("thinking_budget"):
                warn.append(f"Thinking budget {tbn}: below -1 (unlimited); the model server may refuse it.")
            cur["thinking_budget"] = tbn
    if "sampling" in data:
        cur["sampling"] = check_sampling(data["sampling"], cur.get("sampling"), warn)
    if "json_mode" in data:
        cur["json_mode"] = bool(data["json_mode"])
    if not dry:
        settings.save(new)
    return new, warn


def register(app, authed):
    router = APIRouter()

    def need(request: Request):
        if not authed(request):
            raise HTTPException(status_code=401, detail="login required")

    @router.get("/api/settings")
    def get_settings(request: Request):
        need(request)
        s = settings.load()
        return {"settings": s, "caps": {m: caps(capname(m, v)) for m, v in s.items()}}

    @router.post("/api/settings/save")
    async def save_settings(request: Request):
        need(request)
        data = await request.json()
        if data.get("model") not in settings.DEFAULTS:
            raise HTTPException(status_code=400, detail="unknown model")
        try:
            _, warn = apply(data["model"], data)
        except (ValueError, TypeError) as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"ok": True, "warn": warn}

    @router.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request):
        if not authed(request):
            return RedirectResponse("/login")
        import ui_server, ui_account, ui_curator, ui_servers, ui_prompts, power, ui_tuning, ui_git, ui_update, ui_web, ui_sandbox, ui_chats, ui_groups, ui_tagcolors
        return ui_extra.PAGE.replace("__BODY__", HTML + ui_server.HTML + ui_curator.HTML + ui_prompts.HTML + ui_git.HTML + ui_web.HTML + ui_servers.HTML + ui_groups.HTML + ui_account.HTML + ui_tuning.HTML + ui_sandbox.HTML + ui_chats.HTML + power.HTML + ui_tagcolors.HTML + ui_update.HTML + LOOK).replace("__ACTIVE__", "settings")

    import downloads
    downloads.register(app, authed)
    import ui_server
    ui_server.register(app, authed)
    import ui_account
    ui_account.register(app, authed)
    import ui_curator
    ui_curator.register(app, authed)
    import ui_history
    ui_history.register(app, authed)
    import ui_queue
    ui_queue.register(app, authed)
    import ui_prompts
    ui_prompts.register(app, authed)
    import ui_tuning
    ui_tuning.register(app, authed)
    import ui_git
    ui_git.register(app, authed)
    import ui_update
    ui_update.register(app, authed)
    import ui_hardware
    ui_hardware.register(app, authed)
    import ui_web
    ui_web.register(app, authed)
    import ui_sandbox
    ui_sandbox.register(app, authed)
    import ui_groups
    ui_groups.register(app, authed)
    import ui_cpu
    ui_cpu.register(app, authed)
    import remote
    remote.register(app, authed)
    import power
    power.register(app, authed)
    import ui_tagcolors
    ui_tagcolors.register(app, authed)
    app.include_router(router)


# The look of the Settings page, on top of every section's own markup: a title, the sections gathered into groups under
# large headings, an index of the groups in a row under the title (it stays under the top bar as you scroll), flat
# sections in place of boxes, and the whole width of a wide window. Only this page: the other pages keep their cards.
# Pop-ups are outside <main>, so they keep their box.
LOOK = r"""
<style>
body.setpage main{max-width:none}
#stitle{font-size:26px;margin:4px 0 0}
#sidx{position:sticky;top:52px;z-index:4;display:flex;gap:4px;overflow-x:auto;background:var(--bg);padding:8px 0;border-bottom:1px solid var(--line);scrollbar-width:thin}
#sidx a{flex:none;padding:5px 10px;border-radius:8px;color:var(--mut);text-decoration:none;font-size:14px;white-space:nowrap;cursor:pointer}
#sidx a:hover{color:var(--ink);background:var(--card)}
.sgrp{margin-top:30px;scroll-margin-top:108px}
.sgrp>h2{font-size:22px;margin:0;padding-bottom:6px;border-bottom:2px solid var(--line)}
.sgrp:empty,.sgrp.none{display:none}
body.setpage #pp{display:none}
body.setpage main .card{background:none;border:0;border-bottom:1px solid var(--line);border-radius:0;padding:14px 0 12px;margin:0}
body.setpage main .card>h3,body.setpage main .card>details>summary{font-size:17px}
body.setpage main button{padding:6px 12px;border-radius:8px;font-size:14px}
@media (min-width:1000px){
 body.setpage main{padding:12px 32px}
 body.setpage .fld{justify-content:flex-start}
 body.setpage .fld label{flex:0 0 320px}
 body.setpage .fld select,body.setpage .fld input[type=text],body.setpage .fld input[type=password]{max-width:460px}
}
</style>
<script>
(function(){
document.body.classList.add("setpage");
// The groups, in the order shown, and which of the page's blocks each holds. The Chats section is drawn by its own
// script next to the model cards a moment after the page opens: tidy() moves it into its group. The prompts have no group:
// each model's prompts card is moved into a Prompts dropdown on that model's own card (power.py), and the block they
// start in stays hidden so they do not show at the bottom first. Limits have no group either: each model's limits go into
// its own card (ui_tuning.py), and the Assistant's are in the Chats section.
const GROUPS=[["Models",["mm","sp","cu"]],["Servers",["sv","srv","grp"]],["Chats",[]],["Git servers",["gitsv"]],
 ["Account",["ac","tc"]],["Updates",["upd"]]];
const main=$("main"),idx=h("div",{id:"sidx","aria-label":"Sections of this page"}),box={};
const secs=GROUPS.map(function(g){
 const s=h("section",{class:"sgrp"},h("h2",{},g[0]));box[g[0]]=s;
 g[1].forEach(function(id){const e=document.getElementById(id);if(e)s.append(e)});
 idx.append(h("a",{onclick:function(){s.scrollIntoView({behavior:"smooth",block:"start"})}},g[0]));
 return s});
main.prepend(h("h1",{id:"stitle"},"Settings"),idx,...secs);
function tidy(){
 document.querySelectorAll("main .card").forEach(function(c){
  const t=c.querySelector(":scope>h3"),g=c.closest(".sgrp");
  if(t&&t.textContent.trim()==="Chats"&&g!==box["Chats"]){box["Chats"].append(c);return}
  // a section named like its group does not say the name twice
  if(t&&g&&!t.hidden&&t.textContent.trim()===g.querySelector(":scope>h2").textContent)t.hidden=true});
 secs.forEach(function(s){s.classList.toggle("none",!s.querySelector(".card"))})}
let t=null;
new MutationObserver(function(){if(!t)t=setTimeout(function(){t=null;tidy()},300)}).observe(main,{childList:true,subtree:true});
tidy();
})();
</script>
"""

HTML = r"""
<style>
.fld{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0}
.fld.off{opacity:.4}
.fld input[type=number]{width:120px}
input,select{background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:8px 10px;box-sizing:border-box}
.fld label{flex:0 1 auto;min-width:0;overflow-wrap:anywhere}
.fld input[type=checkbox]{flex:none}
.fld select{flex:1;min-width:0;max-width:100%}
.fld input[type=text],.fld input[type=password]{flex:1;min-width:160px}   /* never squeezed to nothing beside a long label on a phone */
#ac input{display:block;width:100%;margin:0 0 12px}
#ac button{display:block;margin-top:4px}
</style>
<div id="sp"></div>
<script>
const NAMES={qwen:"Sweeper: sweep and ask",gpt:"Reviewer: review and chat",cur:"Curator: curate",pa:"Assistant: chat and jobs",hp:"Helper: jobs for the Assistant and chat memory"};
const LAB={sweep:"Sweep",ask:"Ask",review:"Review",chat:"Chat",curate:"Curate",job:"Job",memory:"Memory"};
function num(v,step){const e=h("input",{type:"number"});e.value=v;if(step)e.step=step;return e}
function fld(label,el,off){return h("div",{class:"fld"+(off?" off":"")},h("label",{},label),el)}
// Warning popup listing settings that may not be safe. With a yes label it asks (true: go ahead); without, it informs.
window.warnPop=function(title,items,yes,no){return new Promise(res=>{
 const ov=h("div",{style:"position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.6);z-index:60;display:flex;align-items:center;justify-content:center;padding:16px"});
 const done=v=>{ov.remove();res(v)};
 const btns=yes?[h("button",{class:"pri",onclick:()=>done(true)},yes),h("button",{onclick:()=>done(false)},no||"Go back")]:[h("button",{class:"pri",onclick:()=>done(true)},"OK")];
 ov.append(h("div",{class:"card pop",style:"max-width:520px;width:100%;max-height:90vh;overflow:auto"},h("h3",{},"⚠ "+title),
  h("ul",{style:"margin:0 0 12px;padding-left:18px"},...items.map(t=>h("li",{class:"mut",style:"margin-bottom:6px"},t))),...btns));
 document.body.append(ov)})};
// After a settings change: tasks that failed earlier (often because a limit was too small) can go again now.
window.offerRetry=async function(){try{
 const d=await api("/api/failed");if(!d.items.length)return;
 const list=d.items.slice(0,10).map(x=>x.what+(x.why?": "+x.why:""));if(d.items.length>10)list.push("and "+(d.items.length-10)+" more");
 if(await window.warnPop(d.items.length+(d.items.length===1?" failed task is":" failed tasks are")+" waiting. Retry them with the new settings?",list,"Retry all now","Not now"))
  await fetch("/api/failed/act",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({all:true})})}catch(e){}};
function card(m,s,cp){
 const t=num(s.temperature,"0.05"),mt={};
 const rows=Object.keys(s.max_tokens).map(k=>{mt[k]=num(s.max_tokens[k]);return fld((LAB[k]||k)+" max tokens",mt[k],false)});
 const th=h("input",{type:"checkbox"});th.checked=!!s.thinking;th.disabled=!cp.thinking;
 const re=h("select",{},...["low","medium","high"].map(o=>h("option",{value:o},o)));re.value=s.reasoning_effort||"low";re.disabled=!cp.reasoning_effort;
 const msg=h("div",{class:"mut"});
 const SP=[["top_p","Top-p","0 to 1",".01"],["top_k","Top-k","0 to 1000","1"],["min_p","Min-p","0 to 1",".01"],["typical_p","Typical-p","0 to 1",".01"],["repeat_penalty","Repeat penalty","0.5 to 2",".01"],["repeat_last_n","Repeat window (tokens)","-1 to 65536","1"],["presence_penalty","Presence penalty","-2 to 2",".05"],["frequency_penalty","Frequency penalty","-2 to 2",".05"],["mirostat","Mirostat (0 off, 1 or 2)","0 to 2","1"],["mirostat_tau","Mirostat target","0 to 20",".5"],["mirostat_eta","Mirostat rate","0 to 1",".01"],["dry_multiplier","DRY repeat blocker","0 to 5",".05"],["dry_base","DRY base","1 to 4",".05"],["dry_allowed_length","DRY allowed length","1 to 100","1"],["xtc_probability","XTC probability","0 to 1",".01"],["xtc_threshold","XTC threshold","0 to 0.5",".01"],["seed","Seed (-1 random)","-1 and up","1"]];
 const sp={},sr=[],sv=s.sampling||{};
 SP.forEach(function(a){const e=h("input",{type:"number",step:a[3],placeholder:"default"});e.value=sv[a[0]]==null?"":sv[a[0]];sp[a[0]]=e;sr.push(fld(a[1]+" ("+a[2]+")",e,false))});
 const jm=h("input",{type:"checkbox"});jm.checked=!!s.json_mode;
 const tb=num(s.thinking_budget==null?"":s.thinking_budget);tb.disabled=!cp.thinking_budget;
 function mir(){const on=Number(sp.mirostat.value||0)>0;["top_k","top_p","min_p","typical_p"].forEach(function(k){sp[k].disabled=on});["mirostat_tau","mirostat_eta"].forEach(function(k){sp[k].disabled=!on})}
 sp.mirostat.oninput=mir;mir();
 const go=async()=>{msg.textContent="";
  const b={model:m,temperature:t.value,max_tokens:{}};
  for(const k in mt)b.max_tokens[k]=mt[k].value;
  if(cp.thinking)b.thinking=th.checked;
  if(cp.reasoning_effort)b.reasoning_effort=re.value;
  try{await api("/api/settings/save",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)});msg.textContent="Saved."}
  catch(e){msg.textContent=e.message}};
 (window.COLS=window.COLS||{})["m_"+m]=()=>{const b={model:m,temperature:t.value,max_tokens:{}};for(const k in mt)b.max_tokens[k]=mt[k].value;if(cp.thinking)b.thinking=th.checked;if(cp.reasoning_effort)b.reasoning_effort=re.value;b.sampling={};for(const k in sp)b.sampling[k]=sp[k].value;b.json_mode=jm.checked;if(cp.thinking_budget)b.thinking_budget=tb.value;return b};
 return h("div",{class:"card"},h("h3",{},NAMES[m]),
  h("div",{class:"mut"},s.model_file+" · context "+s.context.toLocaleString()),
  fld("Temperature",t,false),...rows,
  fld("Thinking",th,!cp.thinking),
  fld("Reasoning effort",re,!cp.reasoning_effort),fld("Thinking budget (tokens, -1 unlimited)",tb,!cp.thinking_budget),fld("Force valid JSON (experimental)",jm,false),h("details",{},h("summary",{class:"mut"},"Sampling (blank uses the server default)"),...sr),
  h("button",{class:"pri",onclick:()=>window.applyAll()},"Apply all"),msg)}
async function load(){const d=await api("/api/settings");
 $("#sp").replaceChildren(...Object.keys(NAMES).map(m=>card(m,d.settings[m],d.caps[m])))}
function gb(n){return n>=1e9?(n/1e9).toFixed(1)+" GB":Math.round(n/1e6)+" MB"}
let dlT=null,MODELS=[];
async function dlDel(m){
 const sp=m.name.match(/^(.*)-\d{5}-of-(\d{5})\.gguf$/);
 const grp=sp?MODELS.filter(x=>x.name.startsWith(sp[1]+"-")&&x.name.endsWith("-of-"+sp[2]+".gguf")):[m];
 const size=grp.reduce((a,x)=>a+x.size,0);
 const ok=await holdConfirm("Delete "+(sp?sp[1]+" ("+grp.length+" parts)":m.name)+"?",gb(size)+" will be deleted from the server and cannot be undone. You can download it again from a link.");
 if(!ok)return;
 const r=await dlPost("/api/models/delete",{name:m.name});
 if(!r.ok)alert(r.detail||"Could not delete");
 dlLoad()}
const dlUrl=h("input",{type:"text",placeholder:"https://huggingface.co/.../model.gguf",style:"display:block;width:100%;margin:0 0 12px"});
const dlModels=h("div"),dlList=h("div");
async function dlPost(path,body){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
 const j=await r.json().catch(()=>({}));return{ok:r.ok,status:r.status,detail:j.detail||""}}
async function dlStart(url,ok){const r=await dlPost("/api/download/start",{url:url,confirmed:ok});
 if(r.status===409&&String(r.detail).startsWith("third_party:")){
  const host=r.detail.slice(12);
  if(confirm("Third-party warning: "+host+" is not Hugging Face. Files from other sites are not checked and may be unsafe or not what they claim. Download anyway?"))return dlStart(url,true);
  return}
 if(!r.ok){alert(r.detail||"Could not start");return}
 dlUrl.value="";dlLoad()}
// The model files on this server: held by the Servers card (ui_servers.py), under This server.
window.modelsNode=h("div",{},dlModels,
 h("div",{style:"margin-top:12px"},dlUrl),h("button",{class:"pri",style:"display:block;margin-top:4px",onclick:()=>dlUrl.value.trim()&&dlStart(dlUrl.value.trim(),false)},"Download"),dlList);
async function dlLoad(){clearTimeout(dlT);const d=await api("/api/models");
 MODELS=d.models;if(window.refreshModelFiles)window.refreshModelFiles(d.models.map(x=>x.name));dlModels.replaceChildren(...d.models.map(m=>h("div",{class:"fld"},h("span",{style:"flex:1;min-width:0;overflow-wrap:anywhere"},m.name),h("span",{class:"mut",style:"white-space:nowrap;text-align:right"},gb(m.size)+(m.use&&m.use.length?" · in use":"")),h("button",{style:(m.use&&m.use.length?"opacity:.35;":"")+"flex:none;width:44px;margin-left:10px;padding:2px 0;min-width:0",title:m.use&&m.use.length?"In use by "+m.use.join(", "):"Delete",onclick:()=>{if(m.use&&m.use.length)alert("In use by "+m.use.join(", ")+". Pick another model there first.");else dlDel(m)}},"🗑"))));
 dlList.replaceChildren(...d.downloads.map(x=>{
  const live=x.status==="running"||x.status==="starting";
  const line=x.status==="failed"?"Failed: "+x.error:x.status==="interrupted"?"Interrupted at "+gb(x.done):gb(x.done)+" of "+(x.total?gb(x.total):"unknown size");
  const r=h("div",{style:"padding:8px 0"},h("div",{},x.name+(x.third_party?" ("+x.host+")":"")),
   h("progress",{max:x.total||1,value:x.done,style:"width:100%"}),h("div",{class:"mut"},line));
  if(!live)r.append(h("button",{onclick:()=>dlStart(x.url,x.third_party)},"Resume"));
  r.append(h("button",{onclick:async()=>{await dlPost("/api/download/cancel",{name:x.name});dlLoad()}},"Cancel"));
  return r}));
 if(d.downloads.some(x=>x.status==="running"||x.status==="starting"))dlT=setTimeout(dlLoad,2000)}
load();dlLoad();
</script>
"""
