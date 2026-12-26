"""Find Ancestry's Delete person flow on one person page. Every write request of our tab is
blocked while the menu and modal are opened, so nothing can be deleted. Usage: explore_delete.py <pid>"""
import json
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

pid = sys.argv[1]
DUMP = """(()=>{const vis=e=>!!(e.offsetParent||e.getClientRects().length);
 const mods=[...document.querySelectorAll('[role=dialog],.modal,.ui-dialog,[class*=modal],[class*=Modal]')]
   .filter(vis).filter(e=>/delete person/i.test(e.innerText||'') && [...e.querySelectorAll('button')].some(b=>vis(b)&&/^delete$/i.test(b.innerText.trim())))
   .sort((x,y)=>x.innerText.length-y.innerText.length);
 const m=mods[0]; if(!m) return null;
 return {cls:String(m.className).slice(0,120), id:m.id, text:m.innerText.slice(0,1500),
   buttons:[...m.querySelectorAll('button,a,input[type=submit],input[type=button]')].filter(vis).map(b=>({tag:b.tagName,id:b.id,
     cls:String(b.className).slice(0,80),text:(b.innerText||b.value||'').trim().slice(0,60),href:b.getAttribute('href'),
     data:Object.fromEntries([...b.attributes].filter(a=>a.name.startsWith('data-')).map(a=>[a.name,a.value.slice(0,300)]))})),
   inputs:[...m.querySelectorAll('input,select,textarea')].map(i=>({id:i.id,name:i.name,type:i.type,value:i.value})),
   forms:[...m.querySelectorAll('form')].map(f=>({action:f.getAttribute('action'),method:f.method}))}})()"""
MENU = """[...document.querySelectorAll('#treeEditButton ~ * a, #treeEditButton ~ * button, [aria-labelledby=treeEditButton] *')]
  .filter(e=>e.offsetParent && (e.tagName==='A'||e.tagName==='BUTTON')).map(e=>({id:e.id,text:e.innerText.trim().slice(0,50)}))"""

with anc.Ancestry() as a:
    t = a.tab
    a.ensure(f"{anc.ANC}/family-tree/person/tree/{anc.TREE_ID}/person/{pid}/facts")
    info = {}
    trig = ("document.getElementById('treeEditButton').click();"
            "setTimeout(()=>{window.__menu=" + MENU.replace("\n", " ") + ";"
            "const d=document.getElementById('deletePerson'); window.__del=d?{tag:d.tagName,text:d.innerText,"
            "data:Object.fromEntries([...d.attributes].map(a=>[a.name,a.value.slice(0,300)]))}:null; if(d) d.click()},1500)")
    caught = t.intercept(trig, "__never__", lambda u, b: False, timeout=8, abort_others=True)
    time.sleep(2)
    info["menu"] = t.js("window.__menu")
    info["deletePerson"] = t.js("window.__del")
    info["modal"] = t.js(DUMP)
    info["blocked_writes"] = caught
    print(json.dumps(info, indent=1, ensure_ascii=False))
    # look for the delete URL in the page's scripts/config, without sending anything
    info2 = t.js("""(()=>{const out=[]; for (const s of document.scripts){const x=s.textContent||'';
       const m=x.match(/[^"' ]*[dD]elete[pP]erson[^"' ]*/g); if(m) out.push(...m.slice(0,10))} return [...new Set(out)].slice(0,30)})()""")
    print(json.dumps({"script_mentions": info2}, indent=1))
