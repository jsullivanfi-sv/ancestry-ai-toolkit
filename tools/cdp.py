"""Stdlib-only CDP client that works only in tabs it creates itself.

It never lists, reads, navigates or closes any other tab: a new tab is made with
Target.createTarget on the browser websocket and addressed by its own targetId.
"""

import base64
import json
import os
import socket
import struct
import time
import urllib.parse
import urllib.request

def _cdp_endpoint():
    """CHROME_CDP_URL (e.g. http://localhost:9222) wins; otherwise ANC_CDP_HOST / ANC_CDP_PORT."""
    url = os.environ.get("CHROME_CDP_URL", "").strip()
    host, port = "localhost", 9222
    if url:
        u = urllib.parse.urlparse(url if "://" in url else "http://" + url)
        host = u.hostname or host
        port = u.port or port
    host = os.environ.get("ANC_CDP_HOST", host)
    port = int(os.environ.get("ANC_CDP_PORT", port))
    return host, port


HOST, PORT = _cdp_endpoint()


class RawWS:
    """Minimal RFC6455 client. No Origin header (Chrome rejects it)."""

    def __init__(self, url, timeout=30):
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\n"
               f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("websocket handshake: connection closed")
            resp += chunk
        head, _, self._buf = resp.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0] + b" ":
            raise RuntimeError("websocket handshake failed: " + head[:120].decode(errors="replace"))

    def send(self, text):
        payload = text.encode()
        mask = os.urandom(4)
        n = len(payload)
        hdr = bytearray([0x81])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(hdr) + mask + masked)

    def _read(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(max(65536, n - len(self._buf)))
            if not chunk:
                raise EOFError("websocket closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def recv(self, timeout=30):
        self.sock.settimeout(timeout)
        parts = []
        while True:
            b1, b2 = self._read(2)
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            data = self._read(ln)
            op = b1 & 0x0F
            if op == 0x8:
                raise EOFError("websocket closed by peer")
            if op in (0x9, 0xA):
                continue
            parts.append(data)
            if b1 & 0x80:
                return b"".join(parts).decode(errors="replace")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


class Conn:
    """JSON-RPC over one websocket; buffers events while waiting for replies."""

    def __init__(self, url):
        self.ws = RawWS(url)
        self._id = 0
        self.events = []

    def call(self, method, params=None, timeout=45):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise TimeoutError(f"CDP {method} timed out")
            msg = json.loads(self.ws.recv(left))
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)

    def pump(self, seconds):
        """Collect events for a while."""
        end = time.time() + seconds
        while time.time() < end:
            try:
                msg = json.loads(self.ws.recv(max(0.05, end - time.time())))
            except (socket.timeout, TimeoutError):
                break
            if "method" in msg:
                self.events.append(msg)

    def close(self):
        self.ws.close()


# Optional routing to separate Chrome profiles: Findmypast and "everything else".
# Defaults are PORT+1 and PORT+2; if nothing answers there, PORT is used.
PORT_FMP = int(os.environ.get("ANC_CDP_PORT_FMP", PORT + 1))
PORT_OPEN = int(os.environ.get("ANC_CDP_PORT_OPEN", PORT + 2))
_FMP_SUFFIXES = ("findmypast.co.uk", "findmypast.com", "findmypast.ie", "findmypast.com.au")
_SIGNED_IN_SUFFIXES = ("ancestry.com", "ancestry.co.uk", "ancestry.ca", "ancestry.com.au",
                       "ancestrylibrary.com", "ancestrycdn.com", "mfcreative.com", "familysearch.org",
                       "newspapers.com", "fold3.com", "myheritage.com", "scotlandspeople.gov.uk",
                       "rootsireland.ie", "google.com")


def _routing_on():
    return "ANC_CDP_PORT" not in os.environ and os.environ.get("ANC_CDP_ROUTE") != "0"


def _host_matches(host, suffixes):
    return any(host == s or host.endswith("." + s) for s in suffixes)


def port_for(url):
    """Browser port for a URL: PORT_FMP Findmypast, PORT signed-in sites, PORT_OPEN everything else; None if no host."""
    url = (url or "").strip()
    if not url or url.lower().startswith(("about:", "data:", "chrome:")):
        return None
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    if not host:
        return None
    if _host_matches(host, _FMP_SUFFIXES):
        return PORT_FMP
    if _host_matches(host, _SIGNED_IN_SUFFIXES):
        return PORT
    return PORT_OPEN


def _choose_port(url):
    """Port to open a tab for url in: port_for(url), or PORT if routing is off, unrouted, or unanswered."""
    p = port_for(url) if _routing_on() else None
    if p is None or p == PORT:
        return PORT
    try:
        urllib.request.urlopen(f"http://{HOST}:{p}/json/version", timeout=5).read()
    except Exception:
        return PORT
    return p


def browser_ws(port=PORT):
    info = json.loads(urllib.request.urlopen(f"http://{HOST}:{port}/json/version", timeout=10).read())
    return info["webSocketDebuggerUrl"]


class Tab:
    """A tab this process created. Closed on exit/close(); never any other tab."""

    def __init__(self, url="about:blank", settle=0):
        self._open(_choose_port(url))
        self._last_nav = 0.0
        if url != "about:blank":
            self.goto(url, settle=settle)

    def _open(self, port):
        self.port = port
        self._browser = Conn(browser_ws(port))
        res = self._browser.call("Target.createTarget", {"url": "about:blank", "background": True})
        self.target_id = res["targetId"]
        self.conn = Conn(f"ws://{HOST}:{port}/devtools/page/{self.target_id}")
        self.conn.call("Page.enable")
        self.conn.call("Runtime.enable")
        # Background tabs are throttled and never paint canvas image viewers; pretend focus
        # so screenshots work without bringing the tab to the front of the user's window.
        self.conn.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        try:
            self.conn.call("Page.setWebLifecycleState", {"state": "active"})
        except RuntimeError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def throttle(self, gap=1.0):
        wait = self._last_nav + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        self._last_nav = time.time()

    def goto(self, url, settle=2.0, wait_load=True, timeout=45):
        self.throttle()
        if _routing_on() and port_for(url) is not None:
            want = _choose_port(url)
            if want != self.port:
                self.close()
                self._open(want)
        self.conn.events.clear()
        self.conn.call("Page.navigate", {"url": url})
        if wait_load:
            end = time.time() + timeout
            while time.time() < end:
                if any(e["method"] == "Page.loadEventFired" for e in self.conn.events):
                    break
                self.conn.pump(0.5)
        time.sleep(settle)

    def js(self, expr, timeout=45):
        """Evaluate JS with awaitPromise; returns the value or raises on exception."""
        res = self.conn.call("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                                  "awaitPromise": True}, timeout)
        if "exceptionDetails" in res:
            d = res["exceptionDetails"]
            msg = (d.get("exception") or {}).get("description") or d.get("text")
            raise RuntimeError(f"JS error: {str(msg)[:400]}")
        return res.get("result", {}).get("value")

    def fetch_json(self, url, method="GET", body=None, headers=None, timeout=45):
        """fetch() from inside the page, so the page's own session cookies are used.

        Returns {"status": int, "json": obj|None, "text": str|None}. Cookies never leave the page.
        """
        self.throttle()
        opts = {"method": method, "credentials": "include",
                "headers": dict({"Accept": "application/json"}, **(headers or {}))}
        if body is not None:
            opts["body"] = body if isinstance(body, str) else json.dumps(body)
            opts["headers"].setdefault("Content-Type", "application/json")
        expr = (f"fetch({json.dumps(url)}, {json.dumps(opts)}).then(async r => {{"
                "const t = await r.text(); let j = null; try {{ j = JSON.parse(t) }} catch(e) {{}}"
                "return {status: r.status, json: j, text: j === null ? t.slice(0, 4000) : null};"
                "})")
        return self.js(expr, timeout)

    def wait_for(self, js_cond, timeout=20, every=0.5):
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self.js(js_cond):
                    return True
            except RuntimeError:
                pass
            time.sleep(every)
        return False

    def intercept(self, trigger_js, match, decide, timeout=30, abort_others=True, probe=True):
        """Run trigger_js with every request of this tab paused at the request stage.

        GETs continue. A non-GET whose URL contains `match` is shown to decide(url, body),
        which returns True (send it) or False (fail it, so nothing reaches the server). Other
        non-GETs are failed when abort_others. With probe, a dummy POST must be caught first,
        proving interception works, before trigger_js runs (raises RuntimeError if not).
        Returns [{"url", "body", "sent"}] for the matching requests.
        """
        caught = []
        self.conn.call("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
        try:
            def service(want_probe=False):
                hit = False
                for e in list(self.conn.events):
                    if e["method"] != "Fetch.requestPaused":
                        continue
                    self.conn.events.remove(e)
                    p = e["params"]
                    rq, rid = p["request"], p["requestId"]
                    if rq["method"] in ("GET", "HEAD", "OPTIONS"):
                        self.conn.call("Fetch.continueRequest", {"requestId": rid})
                        continue
                    if "__anc_intercept_probe__" in rq["url"]:
                        self.conn.call("Fetch.failRequest", {"requestId": rid, "errorReason": "Aborted"})
                        hit = True
                        continue
                    if match in rq["url"]:
                        body = rq.get("postData")
                        if body is None and rq.get("hasPostData") and p.get("networkId"):
                            try:
                                body = self.conn.call("Network.getRequestPostData",
                                                      {"requestId": p["networkId"]}).get("postData")
                            except RuntimeError:
                                body = None
                        send = bool(decide(rq["url"], body))
                        caught.append({"url": rq["url"], "body": body, "sent": send})
                        if send:
                            self.conn.call("Fetch.continueRequest", {"requestId": rid})
                            continue
                    elif not abort_others:
                        self.conn.call("Fetch.continueRequest", {"requestId": rid})
                        continue
                    self.conn.call("Fetch.failRequest", {"requestId": rid, "errorReason": "Aborted"})
                return hit

            if probe:
                self.js("fetch('/__anc_intercept_probe__', {method: 'POST', body: 'x'}).catch(() => 0), 1")
                end, ok = time.time() + 6, False
                while time.time() < end and not ok:
                    self.conn.pump(0.3)
                    ok = service()
                if not ok:
                    raise RuntimeError("request interception did not engage; refusing to click")
            self.js(trigger_js)
            end, first = time.time() + timeout, None
            while time.time() < end:
                self.conn.pump(0.3)
                service()
                if caught and first is None:
                    first = time.time()
                if first and time.time() - first > 2:  # catch any follow-up request too
                    break
        finally:
            try:
                self.conn.pump(0.2)
                for e in list(self.conn.events):
                    if e["method"] == "Fetch.requestPaused":
                        self.conn.events.remove(e)
                        rid = e["params"]["requestId"]
                        if e["params"]["request"]["method"] in ("GET", "HEAD", "OPTIONS"):
                            self.conn.call("Fetch.continueRequest", {"requestId": rid})
                        else:
                            self.conn.call("Fetch.failRequest", {"requestId": rid, "errorReason": "Aborted"})
            finally:
                self.conn.call("Fetch.disable")
        return caught

    def screenshot(self, path, clip=None):
        params = {"format": "png"}
        if clip:
            params["clip"] = dict(clip, scale=1)
            params["captureBeyondViewport"] = True
        data = self.conn.call("Page.captureScreenshot", params, timeout=60)["data"]
        with open(path, "wb") as fh:
            fh.write(base64.b64decode(data))
        return path

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass
        try:
            self._browser.call("Target.closeTarget", {"targetId": self.target_id})
        except Exception:
            pass
        self._browser.close()
