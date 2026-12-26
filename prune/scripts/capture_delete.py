"""Capture (and block) the request Ancestry's Delete person modal sends. Every request of our
tab, GETs included, is paused and failed after the Delete click, so nothing is deleted.
Usage: capture_delete.py <pid>"""
import json
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

pid = sys.argv[1]
MODAL = ("[...document.querySelectorAll('#modalFixed')].find(e=>e.getClientRects().length && /delete person/i.test(e.innerText))")

with anc.Ancestry() as a:
    t = a.tab
    a.ensure(f"{anc.ANC}/family-tree/person/tree/{anc.TREE_ID}/person/{pid}/facts")
    t.js("document.getElementById('treeEditButton').click()")
    if not t.wait_for("!!document.getElementById('deletePerson')", timeout=10):
        sys.exit("no deletePerson")
    t.js("document.getElementById('deletePerson').click()")
    if not t.wait_for(f"!!({MODAL})", timeout=10):
        sys.exit("no modal")
    c = t.conn
    c.call("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
    caught = []
    try:
        # probe: prove interception works before clicking
        t.js("fetch('/__anc_intercept_probe__', {method: 'GET'}).catch(() => 0), 1")
        ok, end = False, time.time() + 6
        while time.time() < end and not ok:
            c.pump(0.3)
            for e in [e for e in c.events if e["method"] == "Fetch.requestPaused"]:
                c.events.remove(e)
                c.call("Fetch.failRequest", {"requestId": e["params"]["requestId"], "errorReason": "Aborted"})
                ok = ok or "__anc_intercept_probe__" in e["params"]["request"]["url"]
        if not ok:
            sys.exit("interception did not engage; not clicking")
        t.js(f"[...({MODAL}).querySelectorAll('button')].find(b=>/^delete$/i.test(b.innerText.trim())).click(), 1")
        end = time.time() + 12
        while time.time() < end:
            c.pump(0.3)
            for e in [e for e in c.events if e["method"] == "Fetch.requestPaused"]:
                c.events.remove(e)
                p = e["params"]
                rq = p["request"]
                body = rq.get("postData")
                caught.append({"method": rq["method"], "url": rq["url"], "body": body,
                               "type": p.get("resourceType")})
                c.call("Fetch.failRequest", {"requestId": p["requestId"], "errorReason": "Aborted"})
    finally:
        c.pump(0.2)
        for e in [e for e in c.events if e["method"] == "Fetch.requestPaused"]:
            c.call("Fetch.failRequest", {"requestId": e["params"]["requestId"], "errorReason": "Aborted"})
        c.call("Fetch.disable")
    modal_text = t.js(f"({MODAL}) ? ({MODAL}).innerText : null")
    t.js(f"({MODAL}) && [...({MODAL}).querySelectorAll('button')].find(b=>/cancel/i.test(b.innerText))?.click()")
    print(json.dumps({"caught": caught, "modal_after": modal_text}, indent=1))
    time.sleep(2)
    p = anc._person_light(a, pid)
    print(json.dumps({"still_there": p["name"], "family": anc.family_view(p)}))
