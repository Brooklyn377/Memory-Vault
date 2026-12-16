"""The Assistant page (menu: Assistant): the Assistant's memories (memory.py), skills (skills.py), and the Chats card moved
here from the Settings page (ui_chats.py). Registered from ui_extra.register(). Wording approved 2026-12-16.

GET  /api/memory                      {"memories": [{"name", "description", "text"}], "limit": characters per memory}
POST /api/memory {"do": "save", "name", "description", "text"}             a new memory
                 {"do": "update", "old_name", "name", "description", "text"} changes one (a new name renames it)
                 {"do": "delete", "name"}
Your saves follow the same rules as the Assistant's, and a refusal comes back with the same reason.

GET  /api/skills   {"skills": [...], "drafts": [... "new_version"], "limit"}
POST /api/skills {"do": "save"|"update"|"delete"|"approve"|"discard", ...}: like /api/memory; approve and discard take the
                 name of a draft (skills.py)."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import memory
import skills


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

    @router.get("/api/skills")
    def skill_list(request: Request):
        need(request)
        return {"skills": skills.listing(), "drafts": skills.drafts(), "limit": skills.limit()}

    @router.post("/api/skills")
    async def skill_change(request: Request):
        need(request)
        try:
            d = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="the request is not JSON")
        if not isinstance(d, dict):
            raise HTTPException(status_code=400, detail="the request is not a JSON object")
        try:
            do = d.get("do")
            if do == "save":
                said = skills.save(d.get("name"), d.get("description"), d.get("text"))
            elif do == "update":
                said = skills.replace(d.get("old_name"), d.get("name"), d.get("description"), d.get("text"))
            elif do in ("delete", "approve", "discard"):
                said = getattr(skills, do)(d.get("name"))
            else:
                raise ValueError("do is save, update, delete, approve or discard")
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"ok": True, "said": said, "skills": skills.listing(), "drafts": skills.drafts()}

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
<div class="card" id="askills"><h3>Skills</h3>
<div class="mut">Written procedures for tasks that come up again. Call one in any chat by typing /name with your request after it, like /update-proxmox pve2. The Assistant follows it; it never picks one itself.</div>
<div id="sdrafts"></div><div id="slist"></div><div id="sform"></div>
<button class="pri" id="snew" style="margin-top:10px">New skill</button>
<div id="slim"></div>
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
// Skills: the Assistant's drafts waiting for approval, then the skills
let SK={skills:[],drafts:[]};
const post=function(b){return api("/api/skills",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)})};
function sform(s){
 const n=h("input",{type:"text"}),d=h("input",{type:"text"}),t=h("textarea",{}),err=h("div",{class:"mut"});
 if(s){n.value=s.name;d.value=s.description;t.value=s.text}
 const box=$("#sform");
 const save=async function(){err.textContent="";
  const b=s?{do:"update",old_name:s.name,name:n.value.trim(),description:d.value,text:t.value}:{do:"save",name:n.value.trim(),description:d.value,text:t.value};
  try{SK=await post(b);box.replaceChildren();sdraw()}catch(e){err.textContent=e.message}};
 box.replaceChildren(h("div",{class:"mform",style:"margin-top:10px"},
  h("label",{},"Name"),n,h("label",{},"Description"),d,h("label",{},"Text"),t,err,
  h("button",{class:"pri",onclick:save},"Save"),h("button",{style:"margin-left:6px",onclick:function(){box.replaceChildren()}},"Cancel")));
 n.focus()}
async function act(b,title,line,yes){
 if(title&&!await window.warnPop(title,[line],yes))return;
 try{SK=await post(b);sdraw()}catch(e){window.warnPop("Could not do that",[e.message])}}
function srow(s,buttons,mark){
 const text=h("pre",{hidden:true},s.text);
 return h("div",{class:"mrow"},h("div",{class:"mh"},h("div",{},h("b",{},s.name),mark?h("span",{class:"mut"}," "+mark):"",h("div",{class:"mut"},s.description)),
  h("div",{class:"mb"},h("button",{onclick:function(){text.hidden=!text.hidden}},"View"),...buttons)),text)}
function sdraw(){
 const dr=$("#sdrafts");
 if(!SK.drafts.length)dr.replaceChildren();
 else dr.replaceChildren(h("h4",{style:"margin:12px 0 4px"},"Waiting for your approval"),...SK.drafts.map(function(s){
  return srow(s,[h("button",{class:"pri",onclick:function(){
    if(s.new_version)act({do:"approve",name:s.name},"Replace the skill "+s.name+" with this version?","Its current text is replaced by the draft.","Approve");
    else act({do:"approve",name:s.name})}},"Approve"),
   h("button",{onclick:function(){act({do:"discard",name:s.name},"Discard the draft of "+s.name+"?","The Assistant's draft is deleted. This cannot be undone.","Discard")}},"Discard")],
   s.new_version?"(new version)":"")}));
 const l=$("#slist");
 if(!SK.skills.length){l.replaceChildren(h("div",{class:"mut",style:"margin-top:10px"},"No skills yet."));return}
 l.replaceChildren(...SK.skills.map(function(s){
  return srow(s,[h("button",{onclick:function(){sform(s)}},"Edit"),
   h("button",{onclick:function(){act({do:"delete",name:s.name},"Delete the skill "+s.name+"?","/"+s.name+" no longer works, in any chat. This cannot be undone.","Delete")}},"Delete")])}))}
$("#snew").onclick=function(){sform()};
(async function(){
 try{const d=await api("/api/memory");LIST=d.memories;draw()}catch(e){$("#mlist").textContent=e.message}
 try{SK=await api("/api/skills");sdraw()}catch(e){$("#slist").textContent=e.message}
 for(let i=0;i<100&&!window.buildTuning;i++)await new Promise(function(r){setTimeout(r,50)});   // drawn by the script after this one
 if(window.buildTuning){const d=await window.buildTuning(["memory.chars"]);$("#mlim").replaceWith(...Array.from(d.children).slice(1));
  const e=await window.buildTuning(["skills.chars"]);$("#slim").replaceWith(...Array.from(e.children).slice(1))}})();
})();
</script>
"""
