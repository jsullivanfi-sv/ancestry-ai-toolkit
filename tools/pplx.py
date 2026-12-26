#!/usr/bin/env python3
"""Ask Perplexity a question through the signed-in research Chrome; print answer + sources.

Usage: python3 pplx.py "question" [--timeout 150] [--json]
Exit codes: 0 ok, 2 login wall / challenge / limit (no retry), 3 daily cap, 1 other error.
Only ever touches the tab it creates (tools/cdp.py Tab), and always closes it.
"""

import argparse
import datetime
import fcntl
import json
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import Tab  # noqa: E402
import paths  # noqa: E402

RESEARCH = paths.data_path("pplx")  # rate-limit stamp, lock and daily counter
STAMP = os.path.join(RESEARCH, ".pplx-last")
LOCK = os.path.join(RESEARCH, ".pplx-lock")
MIN_GAP = 20
DAILY_CAP = 150
STABLE_SECS = 6


class Blocked(Exception):
    pass


def reserve_slot():
    """Queue behind other lanes (flock), enforce the 20 s gap and the daily cap."""
    os.makedirs(RESEARCH, exist_ok=True)
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        counter = os.path.join(RESEARCH, ".pplx-count-" + datetime.date.today().isoformat())
        try:
            n = int(open(counter).read().strip() or 0)
        except (FileNotFoundError, ValueError):
            n = 0
        if n >= DAILY_CAP:
            print("PPLX DAILY CAP", file=sys.stderr)
            sys.exit(3)
        try:
            last = float(open(STAMP).read().strip())
        except (FileNotFoundError, ValueError):
            last = 0.0
        wait = last + MIN_GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        with open(STAMP, "w") as f:
            f.write(str(time.time()))
        with open(counter, "w") as f:
            f.write(str(n + 1))


STATE_JS = r"""
(() => {
  const body = (document.body && document.body.innerText) || '';
  const roots = Array.from(document.querySelectorAll('div.prose, [id^="markdown-content-"]'))
    .filter(e => !e.parentElement.closest('div.prose, [id^="markdown-content-"]') && !e.closest('aside, nav'));
  const clean = (e) => {
    const c = e.cloneNode(true);
    c.querySelectorAll('a[href^="http"]').forEach(a => {
      const t = (a.innerText || '').trim();
      if (!t || !/\s/.test(t) || /^\+?\d+$/.test(t)) a.remove();
    });
    c.querySelectorAll('[class*="citation"], sup').forEach(x => x.remove());
    c.style.cssText = 'position:fixed;left:-99999px;top:0;width:800px;opacity:0;pointer-events:none';
    document.body.appendChild(c);
    const txt = c.innerText;
    c.remove();
    return txt.replace(/^\s*\+\d+\s*$/gm, '').replace(/\n{3,}/g, '\n\n').trim();
  };
  const answer = roots.map(clean).filter(Boolean).join('\n\n');
  const stop = !!document.querySelector('button[aria-label*="Stop" i], [data-testid*="stop" i]');
  return {url: location.href, title: document.title, answer, stop,
          body: body.slice(0, 1500), hasTextarea: !!document.querySelector('textarea, [contenteditable=true]')};
})()
"""

SOURCES_JS = r"""
(() => {
  const out = [], seen = new Set();
  const root = document.querySelector('main') || document.body;
  root.querySelectorAll('a[href^="http"]').forEach(a => {
    let u = a.href || '', h;
    try { h = new URL(u).hostname; } catch (e) { return; }
    if (/(^|\.)(perplexity\.ai|pplx\.ai)$/.test(h)) return;
    u = u.replace(/#.*$/, '');
    if (seen.has(u)) return;
    seen.add(u);
    const lines = (a.innerText || '').split('\n').map(x => x.trim()).filter(Boolean);
    const t = lines.find(x => /\s/.test(x)) || lines[lines.length - 1] || h;
    out.push({title: t.slice(0, 120), url: u});
  });
  return out;
})()
"""

CLICK_SOURCES_JS = r"""
(() => {
  const b = Array.from(document.querySelectorAll('button, div[role=button]'))
    .find(e => /^\s*(\d+\s+)?sources?\s*$/i.test(e.innerText || '') || /\d+ sources/i.test(e.innerText || ''));
  if (b) { b.click(); return true; }
  return false;
})()
"""

BLOCK_RE = (
    ("login", ("sign in to continue", "log in to continue", "continue with google", "sign up or log in")),
    ("challenge", ("verify you are human", "checking your browser", "just a moment", "captcha")),
    ("limit", ("pro limit", "limit reached", "reached your limit", "out of pro searches", "upgrade to continue")),
)


def check_blocked(state):
    low = (state.get("body") or "").lower() + " " + (state.get("title") or "").lower()
    if state.get("answer"):
        # a real answer on screen; only the limit banner could still matter, so skip
        return
    for kind, needles in BLOCK_RE:
        if any(n in low for n in needles):
            raise Blocked(f"PPLX BLOCKED ({kind}): {state.get('title')!r} {state['url']}")


def ask(question, timeout):
    url = "https://www.perplexity.ai/search?q=" + urllib.parse.quote(question)
    tab = Tab()
    try:
        tab.goto(url, settle=2.0)
        deadline = time.time() + timeout
        last_text, last_change, state = "", time.time(), None
        submitted_manually = False
        while time.time() < deadline:
            time.sleep(1.0)
            try:
                state = tab.js(STATE_JS)
            except RuntimeError:
                continue
            check_blocked(state)
            text = state["answer"]
            on_thread = "/search/" in state["url"]
            if (not on_thread and not text and not submitted_manually and state["hasTextarea"]
                    and time.time() - last_change > 8):
                # ?q= did not submit: type into the main box and press Enter
                tab.js("(() => { const t = document.querySelector('textarea') || "
                       "document.querySelector('[contenteditable=true]'); t.focus(); return true })()")
                tab.conn.call("Input.insertText", {"text": question})
                for typ in ("keyDown", "keyUp"):
                    tab.conn.call("Input.dispatchKeyEvent", {"type": typ, "key": "Enter", "code": "Enter",
                                                              "windowsVirtualKeyCode": 13, "text": "\r"})
                submitted_manually = True
                last_change = time.time()
                continue
            if text != last_text:
                last_text, last_change = text, time.time()
                continue
            if text and not state["stop"] and time.time() - last_change >= STABLE_SECS:
                break
        else:
            if not last_text:
                raise Blocked("PPLX BLOCKED (no answer before timeout): "
                              + (state["body"][:200].replace("\n", " ") if state else "no page state"))
        sources = tab.js(SOURCES_JS) or []
        if not sources:
            try:
                if tab.js(CLICK_SOURCES_JS):
                    time.sleep(2)
                    sources = tab.js(SOURCES_JS) or []
            except RuntimeError:
                pass
        thread_url = tab.js("location.href")
        return {"question": question, "answer": last_text, "sources": sources, "thread_url": thread_url}
    finally:
        tab.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--timeout", type=int, default=150)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    reserve_slot()
    try:
        res = ask(args.question, args.timeout)
    except Blocked as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f"PPLX ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    print(res["answer"])
    print("\nSOURCES:")
    for i, s in enumerate(res["sources"], 1):
        print(f"{i}. {s['title']} - {s['url']}")


if __name__ == "__main__":
    main()
