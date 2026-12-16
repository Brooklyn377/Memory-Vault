"""The Assistant page (menu: Assistant): the Assistant's memories (memory.py), and the Chats card moved here from the Settings
page (ui_chats.py). Skills will join it. Registered from ui_extra.register(). Wording approved 2026-12-16.

GET  /api/memory                      {"memories": [{"name", "description", "text"}], "limit": characters per memory}
POST /api/memory {"do": "save", "name", "description", "text"}             a new memory
                 {"do": "update", "old_name", "name", "description", "text"} changes one (a new name renames it)
                 {"do": "delete", "name"}
Your saves follow the same rules as the Assistant's, and a refusal comes back with the same reason."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import memory


def register(app, authed):
    router = APIRouter()

    def need(request: Request):
        if not authed(request):
            raise HTTPException(status_code=401, detail="login required")

    @router.get("/api/memory")
    def memories(request: Request):
        need(request)
        return {"memories": memory.listing(), "limit": memory.limit()}

    @router.post("/api/memory")
    async def memory_change(request: Request):
        need(request)
        try:
            d = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="the request is not JSON")
        if not isinstance(d, dict):
            raise HTTPException(status_code=400, detail="the request is not a JSON object")
        try:
            if d.get("do") == "save":
                said = memory.save(d.get("name"), d.get("description"), d.get("text"))
            elif d.get("do") == "update":
                said = memory.replace(d.get("old_name"), d.get("name"), d.get("description"), d.get("text"))
            elif d.get("do") == "delete":
                said = memory.delete(d.get("name"))
            else:
                raise ValueError("do is save, update or delete")
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"ok": True, "said": said, "memories": memory.listing()}

    @router.get("/assistant", response_class=HTMLResponse)
    def assistant_page(request: Request):
        if not authed(request):
            return RedirectResponse("/login")
        import ui_extra
        import ui_settings
        import ui_tuning
        import ui_web
        import ui_sandbox
        import ui_chats
        body = ui_settings.SHARED + HTML + ui_tuning.HTML + ui_web.HTML + ui_sandbox.HTML + ui_chats.HTML
        return ui_extra.PAGE.replace("__BODY__", body).replace("__ACTIVE__", "assistant")

    app.include_router(router)


HTML = r"""
<style>
.mrow{padding:10px 0;border-top:1px solid var(--line)}
.mrow .mh{display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap}
.mrow .mb{display:flex;gap:6px;flex:none}
.mrow pre{white-space:pre-wrap;margin:8px 0 0;font-family:inherit}
.mform input,.mform textarea{display:block;width:100%;box-sizing:border-box;margin:4px 0 10px;background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font:inherit}
.mform textarea{min-height:120px}
</style>
<div class="card" id="amem"><h3>Memory</h3>
<div class="mut">What the Assistant remembers across all chats, web and terminal. It saves and changes these itself and says so under its answer; you can change or remove any of them here.</div>
<div id="mlist"></div><div id="mform"></div>
<button class="pri" id="mnew" style="margin-top:10px">New memory</button>
<div id="mlim"></div>
</div>
<div id="achats"></div>
<script>
(function(){
let LIST=[];
function form(m){   // New memory (m undefined) or Edit
 const n=h("input",{type:"text"}),d=h("input",{type:"text"}),t=h("textarea",{}),err=h("div",{class:"mut"});
 if(m){n.value=m.name;d.value=m.description;t.value=m.text}
 const box=$("#mform");
 const save=async function(){err.textContent="";
  const b=m?{do:"update",old_name:m.name,name:n.value.trim(),description:d.value,text:t.value}:{do:"save",name:n.value.trim(),description:d.value,text:t.value};
  try{const r=await api("/api/memory",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)});LIST=r.memories;box.replaceChildren();draw()}
  catch(e){err.textContent=e.message}};
 box.replaceChildren(h("div",{class:"mform",style:"margin-top:10px"},
  h("label",{},"Name"),n,h("label",{},"Description"),d,h("label",{},"Text"),t,err,
  h("button",{class:"pri",onclick:save},"Save"),h("button",{style:"margin-left:6px",onclick:function(){box.replaceChildren()}},"Cancel")));
 n.focus()}
async function del(m){
 if(!await window.warnPop("Delete the memory "+m.name+"?",["The Assistant no longer sees it, in any chat. This cannot be undone."],"Delete"))return;
 try{const r=await api("/api/memory",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({do:"delete",name:m.name})});LIST=r.memories;draw()}
 catch(e){window.warnPop("Could not delete",[e.message])}}
function draw(){
 const l=$("#mlist");
 if(!LIST.length){l.replaceChildren(h("div",{class:"mut",style:"margin-top:10px"},"No memories yet."));return}
 l.replaceChildren(...LIST.map(function(m){
  const text=h("pre",{hidden:true},m.text);
  return h("div",{class:"mrow"},h("div",{class:"mh"},h("div",{},h("b",{},m.name),h("div",{class:"mut"},m.description)),
   h("div",{class:"mb"},h("button",{onclick:function(){text.hidden=!text.hidden}},"View"),
    h("button",{onclick:function(){form(m)}},"Edit"),h("button",{onclick:function(){del(m)}},"Delete"))),text)}))}
$("#mnew").onclick=function(){form()};
(async function(){
 try{const d=await api("/api/memory");LIST=d.memories;draw()}catch(e){$("#mlist").textContent=e.message}
 for(let i=0;i<100&&!window.buildTuning;i++)await new Promise(function(r){setTimeout(r,50)});   // drawn by the script after this one
 if(window.buildTuning){const d=await window.buildTuning(["memory.chars"]);$("#mlim").replaceWith(...Array.from(d.children).slice(1))}})();
})();
</script>
"""
