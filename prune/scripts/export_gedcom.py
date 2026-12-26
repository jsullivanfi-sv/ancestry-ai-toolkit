"""Export the tree GEDCOM through Ancestry's own Export page, then save it to a file.

Usage: python3 export_gedcom.py <out.zip-or-ged>
Clicks Export on /family-tree/tree/<tid>/export in our own tab, waits for the
"Download" link, then fetches that file from inside the page (page cookies) and
writes the bytes. Prints link details, never cookies.
"""
import base64
import json
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

out = sys.argv[1]
LINKS = """(()=>[...document.querySelectorAll('a,button')].filter(e=>e.offsetParent).map(e=>({
  tag:e.tagName, text:(e.innerText||'').trim().slice(0,60), href:e.href||e.getAttribute('href')||'',
  dl:e.getAttribute('download')})).filter(x=>/download|gedcom|\\.ged|\\.zip/i.test(x.text+' '+x.href)))()"""

with anc.Ancestry() as a:
    t = a.tab
    a.ensure(f"{anc.ANC}/family-tree/tree/{anc.TREE_ID}/export")
    clicked = t.js("""(()=>{const b=[...document.querySelectorAll('button')].find(e=>e.offsetParent&&
        /^export$/i.test((e.innerText||'').trim())); if(!b) return false; b.click(); return true})()""")
    print("clicked export:", clicked)
    hits, end = [], time.time() + 900
    while time.time() < end:
        time.sleep(5)
        hits = t.js(LINKS) or []
        if any(h["href"] and not h["href"].startswith("javascript") for h in hits):
            break
    body = (t.js("document.body.innerText") or "")[:600]
    print(json.dumps({"hits": [{k: (v[:160] if isinstance(v, str) else v) for k, v in h.items()} for h in hits],
                      "page_text": body}, indent=1))
    link = next((h["href"] for h in hits if h["href"] and not h["href"].startswith("javascript")), None)
    if not link:
        sys.exit("no download link appeared")
    t.throttle()
    r = t.js(f"""fetch({json.dumps(link)}, {{credentials:'include'}}).then(async r => {{
        const b = new Uint8Array(await r.arrayBuffer()); let s=''; const n=0x8000;
        for (let i=0;i<b.length;i+=n) s+=String.fromCharCode.apply(null, b.subarray(i,i+n));
        return {{status:r.status, type:r.headers.get('content-type'), disp:r.headers.get('content-disposition'),
                 b64:btoa(s)}} }})""", timeout=300)
    data = base64.b64decode(r.pop("b64") or "")
    print(json.dumps({**r, "bytes": len(data)}))
    if r["status"] != 200 or not data:
        sys.exit("download failed")
    with open(out, "wb") as fh:
        fh.write(data)
    print("wrote", out)
