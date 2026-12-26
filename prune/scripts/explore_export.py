"""Look at the tree settings page for the Export tree control (read only, clicks nothing)."""
import json
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

JS = """(()=>{const out=[]; for (const e of document.querySelectorAll('a,button,input[type=button],input[type=submit]')) {
  const t=(e.innerText||e.value||'').trim(); const h=e.getAttribute('href')||'';
  if (/export|gedcom|download/i.test(t+' '+h+' '+(e.id||'')+' '+(e.className||'')))
    out.push({tag:e.tagName, text:t.slice(0,80), href:h, id:e.id, cls:String(e.className).slice(0,80), vis:!!e.offsetParent}) }
  return {url: location.href, title: document.title, hits: out}})()"""

url = sys.argv[1] if len(sys.argv) > 1 else f"{anc.ANC}/family-tree/tree/{anc.TREE_ID}/settings/info"
with anc.Ancestry() as a:
    a.ensure(url)
    print(json.dumps(a.tab.js(JS), indent=1))
