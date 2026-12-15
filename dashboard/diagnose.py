"""Live diagnosis of ONE monitored website: DNS, TCP connection, TLS certificate, homepage request.

Used by the dashboard's "Diagnose" button when a website is down. It answers "why?" in plain words.

Safety:
  * read-only: it never writes to monitor.db and never changes a website's status or history
  * the request names a website from sites.py, never a URL: only those fixed URLs are contacted
  * it only opens the homepage (GET). It never calls a login API, so no login attempt is made
  * at most 3 diagnoses run at once, each has a 20 s budget, and a result is reused for 10 s
Python 3 standard library only.
"""
import copy
import html
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cron" / "shared"))
import netguard

UA_MONITOR = "Mozilla/5.0 (X11; Linux x86_64) SiteMonitor/1.0"  # what the monitor scripts send
UA_BROWSER = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36")
BUDGET_S = 20        # whole diagnosis
STEP_S = 6           # one step
CACHE_S = 10         # reuse a fresh result instead of probing again
KEEP_HEADERS = ("server", "content-type", "location", "retry-after", "via", "cf-ray", "x-cache",
                "x-served-by", "content-length")

_slots = threading.BoundedSemaphore(3)
_cache, _lock = {}, threading.Lock()


# ---------------------------------------------------------------- helpers
def _call_with_timeout(fn, seconds):
    """Run fn() but give up after `seconds` (getaddrinfo has no timeout of its own)."""
    box = {}

    def work():
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001 - handed back to the caller
            box["e"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise TimeoutError("timed out")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def _ms(t0):
    return int((time.perf_counter() - t0) * 1000)


def _step(sid, label, status, detail="", ms=None):
    return {"id": sid, "label": label, "status": status, "detail": detail, "ms": ms}


def _clean(text, limit):
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def _page_text(raw, ctype):
    """(title, short readable excerpt) of a response body. Treated as untrusted text by the UI."""
    body = raw.decode("utf-8", "replace")
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    if m:
        title = _clean(html.unescape(m.group(1)), 120)
    if "html" in (ctype or "").lower() or body.lstrip().startswith("<"):
        body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", body)
        body = re.sub(r"(?s)<[^>]+>", " ", body)
    return title, _clean(html.unescape(body), 240)


def _socket_error_text(e):
    if isinstance(e, ConnectionRefusedError):
        return "connection refused (nothing is listening on that port, or it is blocked)", "refused"
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "no answer before the time limit (a firewall may be dropping the traffic, or the host is down)", "timeout"
    if isinstance(e, ConnectionResetError):
        return "the connection was reset by the other side", "reset"
    return (getattr(e, "strerror", None) or str(e) or e.__class__.__name__), "other"


# ---------------------------------------------------------------- the four steps
def _dns(host, port, budget):
    t0 = time.perf_counter()
    try:
        infos = _call_with_timeout(lambda: socket.getaddrinfo(host, port, type=socket.SOCK_STREAM), budget)
    except socket.gaierror as e:
        return _step("dns", "Name lookup (DNS)", "fail", f"Could not find an address for {host}: {e.strerror or e}", _ms(t0)), []
    except TimeoutError:
        return _step("dns", "Name lookup (DNS)", "fail", f"No answer from the DNS resolver within {budget:.0f} s", _ms(t0)), []
    ips = []
    for i in infos:
        if i[4][0] not in ips:
            ips.append(i[4][0])
    return _step("dns", "Name lookup (DNS)", "ok", f"{host} → {', '.join(ips[:3])}", _ms(t0)), ips


def _tcp(ips, port, budget):
    t0, last, kind = time.perf_counter(), "", "other"
    for ip in ips[:3]:
        try:
            socket.create_connection((ip, port), timeout=max(1, budget / min(3, len(ips)))).close()
            return _step("tcp", f"Connection (port {port})", "ok", f"Connected to {ip}", _ms(t0)), ip
        except OSError as e:
            last, kind = _socket_error_text(e)
            last = f"{ip}: {last}"
    return _step("tcp", f"Connection (port {port})", "fail", f"Could not connect, {last}", _ms(t0)), kind


def _tls(host, ip, port, budget):
    t0 = time.perf_counter()
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((ip, port), timeout=budget) as raw:
            with ctx.wrap_socket(raw, server_hostname=host) as s:
                cert, ver = s.getpeercert(), s.version()
    except ssl.SSLCertVerificationError as e:
        return _step("tls", "Secure connection (TLS)", "fail",
                     f"The certificate was rejected: {e.verify_message or e.reason or e}", _ms(t0)), "cert"
    except ssl.SSLError as e:
        return _step("tls", "Secure connection (TLS)", "fail",
                     f"The secure handshake failed: {e.reason or e}", _ms(t0)), "handshake"
    except OSError as e:
        text, kind = _socket_error_text(e)
        return _step("tls", "Secure connection (TLS)", "fail", f"The secure handshake did not finish, {text}", _ms(t0)), kind
    left, who = None, ""
    try:
        left = int((ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) // 86400)
        who = next((v for rdn in cert.get("subject", ()) for k, v in rdn if k == "commonName"), "")
    except (KeyError, ValueError):
        pass
    detail = f"{ver}" + (f" · certificate for {who}" if who else "") + \
             (f" · expires in {left} days" if left is not None else "")
    return _step("tls", "Secure connection (TLS)", "warn" if left is not None and left < 14 else "ok", detail, _ms(t0)), ""


def _http(url, ua, budget, opener=None):
    """GET the homepage the way the monitor does (redirects followed). Returns a plain dict."""
    t0 = time.perf_counter()
    out = {"status": None, "reason": "", "ms": None, "final_url": url.split("#")[0], "headers": {},
           "title": "", "excerpt": "", "error": "", "ua": "monitor" if ua == UA_MONITOR else "browser"}
    req = urllib.request.Request(url.split("#")[0], headers={"User-Agent": ua, "Accept": "text/html,*/*;q=0.8"})
    try:
        with (opener.open if opener else urllib.request.urlopen)(req, timeout=budget) as r:
            out.update(status=r.status, reason=r.reason, final_url=r.geturl(), headers=r.headers, raw=r.read(8192))
    except urllib.error.HTTPError as e:
        try:
            raw = e.read(8192)
        except Exception:  # noqa: BLE001
            raw = b""
        out.update(status=e.code, reason=e.reason or "", final_url=e.url or out["final_url"], headers=e.headers, raw=raw)
    except urllib.error.URLError as e:
        out["error"] = _socket_error_text(e.reason)[0] if isinstance(e.reason, OSError) else str(e.reason)
    except (socket.timeout, TimeoutError):
        out["error"] = "no answer before the time limit"
    except OSError as e:
        out["error"] = _socket_error_text(e)[0]
    out["ms"] = _ms(t0)
    hdrs, raw = out.pop("headers"), out.pop("raw", b"")
    if hdrs:
        out["headers"] = {k.lower(): _clean(v, 160) for k, v in hdrs.items() if k.lower() in KEEP_HEADERS}
        out["title"], out["excerpt"] = _page_text(raw, hdrs.get("Content-Type", ""))
    return out


# ---------------------------------------------------------------- plain-language verdict
def _v(level, code, title, summary, causes=(), actions=()):
    return {"level": level, "code": code, "title": title, "summary": summary,
            "causes": list(causes), "actions": list(actions)}


def _verdict(host, port, steps, http, alt, fail_kind):
    by = {s["id"]: s for s in steps}
    if by["dns"]["status"] == "fail":
        return _v("bad", "dns", "The website's name can't be found (DNS)",
                  f"This server could not turn {host} into an IP address, so nothing else could be tested.",
                  ["The domain name expired, was removed or was changed", "A DNS outage at the domain's provider",
                   "This server's own DNS resolver is not working"],
                  [f"Run  nslookup {host}  on this server and on your own computer and compare",
                   "Check the domain's DNS records and expiry with whoever manages the domain"])
    if by["tcp"]["status"] == "fail":
        what = {"refused": f"The server actively refused the connection on port {port}",
                "timeout": f"The server did not answer on port {port}"}.get(fail_kind, f"This server could not connect on port {port}")
        return _v("bad", "tcp", what, by["tcp"]["detail"] + ".",
                  ["The web service on that machine is stopped or crashed", "The machine is switched off or unreachable",
                   "A firewall is blocking connections from this server's IP address"],
                  ["Ask the site's host whether the service is running",
                   "If it works from your own computer but not from here, ask them to allow this server's public IP address",
                   f"Test from this server:  curl -v https://{host}:{port}/"])
    if by["tls"]["status"] == "fail":
        return _v("bad", "tls", "The secure (HTTPS) connection fails", by["tls"]["detail"] + ".",
                  ["The certificate expired or does not match the website's name", "The certificate chain is incomplete",
                   "A firewall resets secure connections from this server", "This server's clock is wrong"],
                  ["Check the certificate with  openssl s_client -connect " + f"{host}:{port} -servername {host}",
                   "Renew or fix the certificate if it is expired or wrong"])
    if http["status"] is None:
        return _v("bad", "http_error", "The homepage request failed", (http["error"] or "No reply") + ".",
                  ["The web application is not responding", "A firewall or proxy interrupted the request"],
                  ["Run Test now again to see if it was temporary", "Check the website's own logs or ask its host"])
    code, name = http["status"], http["reason"] or ""
    shown = f"HTTP {code} {name}".strip()
    ms = f" in {http['ms']} ms" if http["ms"] is not None else ""
    if code < 400:
        return _v("ok", "reachable", "The homepage answers normally right now",
                  f"{shown}{ms}. If the dashboard still says DOWN, the failing part is the second check (login or page content), "
                  "or the site has recovered since the last check.",
                  [], ["Press \"Run test now\" to refresh the recorded status",
                       "If it fails again, compare the second check's message below with what the site normally replies"])
    blocked_by_ua = alt is not None and alt["status"] is not None and alt["status"] < 400 and code in (403, 406, 429, 503)
    if code == 403 or code == 406:
        causes = ["A firewall or bot protection (WAF) on the website's side is refusing this server's IP address "
                  "(the usual cause when the site opens fine from your own computer)",
                  "The website only allows certain networks"]
        actions = ["Ask the website's owner to allow-list this server's public IP address",
                   "Confirm: run  curl -I " + f"https://{host}/" + "  here and on your own computer; 403 here only means an IP block"]
        if blocked_by_ua:
            causes.insert(0, "The block is based on the monitor's identity (user-agent): a browser-style request got through")
            actions.insert(0, "Ask the owner to allow the user-agent \"SiteMonitor/1.0\" (or this server's IP)")
        elif alt is not None and alt["status"] is not None:
            causes.append("It is not caused by the monitor's user-agent: a browser-style request is refused too")
        return _v("bad", "http_403", "The website answered but refused this server (HTTP 403)",
                  f"{shown}{ms}. The site is up, but it will not serve this server.", causes, actions)
    table = {
        401: ("The page requires a login (HTTP 401)", ["The homepage URL now needs authentication"], ["Check that the monitored URL is still the public page"]),
        404: ("The page was not found (HTTP 404)", ["The address moved or was removed", "The monitored URL is wrong"], ["Open the URL in a browser and update the monitor's URL if it changed"]),
        429: ("The website is rate-limiting this server (HTTP 429)", ["Too many requests from this IP, or an aggressive bot rule"], ["Ask the owner to exempt this server's IP", "Wait and run the test again"]),
        500: ("The website has an internal error (HTTP 500)", ["The web application crashed or has a bug", "A dependency (database, API) is failing"], ["Tell the site's team; check the application logs"]),
        502: ("The website's gateway got a bad reply (HTTP 502)", ["The application server behind the web server is down or restarting"], ["Tell the site's team; the app process behind their proxy needs attention"]),
        503: ("The website is unavailable (HTTP 503)", ["Maintenance, overload, or the application is stopped"], ["Check whether maintenance is planned; try again shortly"]),
        504: ("The website timed out behind its gateway (HTTP 504)", ["The application is too slow or hung"], ["Tell the site's team; check the application and database load"]),
    }
    t, causes, actions = table.get(code, (
        f"The website replied with an error (HTTP {code})" if code >= 400 else f"Unexpected reply (HTTP {code})",
        ["The server is reachable but returned an error status"], ["Open the URL in a browser; check the website's logs"]))
    if blocked_by_ua:
        causes.insert(0, "A browser-style request succeeded, so the block depends on the monitor's identity (user-agent)")
    return _v("bad", f"http_{code}", t, f"{shown}{ms}.", causes, actions)


# ---------------------------------------------------------------- entry point
def _probe(site):
    t_all, url = time.perf_counter(), site["url"]
    u = urlsplit(url)
    host, https = u.hostname or "", u.scheme == "https"
    port = u.port or (443 if https else 80)
    left = lambda: max(1.0, BUDGET_S - (time.perf_counter() - t_all))
    steps, http, alt, fail_kind, ip = [], None, None, "", None
    # an added website's address was typed in by a user: its redirects must not reach internal services
    guard = netguard.opener(netguard.private_allowed()) if site.get("custom") else None

    s, ips = _dns(host, port, min(STEP_S, left()))
    steps.append(s)
    if s["status"] == "ok":
        s, ip = _tcp(ips, port, min(STEP_S, left()))
        steps.append(s)
        if s["status"] != "ok":
            fail_kind, ip = ip, None
    if ip and https:
        s, fail_kind = _tls(host, ip, port, min(STEP_S, left()))
        steps.append(s)
    elif ip:
        steps.append(_step("tls", "Secure connection (TLS)", "skipped", "This address does not use HTTPS"))
    if not any(x["status"] == "fail" for x in steps):
        http = _http(url, UA_MONITOR, min(STEP_S + 4, left()), guard)
        ok = http["status"] is not None
        steps.append(_step("http", "Homepage request", "ok" if ok and http["status"] < 400 else "fail",
                           (f"HTTP {http['status']} {http['reason']}".strip() if ok else http["error"] or "No reply"), http["ms"]))
        if http["status"] in (403, 406, 429, 503) and left() > 3:
            alt = _http(url, UA_BROWSER, min(STEP_S, left()), guard)
            steps.append(_step("alt", "Same request with a browser-style identity", "info",
                               (f"HTTP {alt['status']} {alt['reason']}".strip() if alt["status"] else alt["error"] or "No reply"), alt["ms"]))
    for sid, label in (("tcp", "Connection"), ("tls", "Secure connection (TLS)"), ("http", "Homepage request")):
        if not any(x["id"] == sid for x in steps):
            steps.append(_step(sid, label if sid != "tcp" else f"Connection (port {port})", "skipped", "Not tested: an earlier step failed"))
    order = ["dns", "tcp", "tls", "http", "alt"]
    steps.sort(key=lambda x: order.index(x["id"]))
    verdict = _verdict(host, port, steps, http or {"status": None, "error": "", "reason": "", "ms": None}, alt, fail_kind)
    return {"site": site["table"], "name": site["name"], "url": url, "host": host, "port": port,
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "elapsed_ms": _ms(t_all),
            "steps": steps, "http": http, "verdict": verdict, "cached": False, "age_s": 0}


def run(site):
    """Diagnose one site (a dict from sites.py). Raises ValueError when too busy."""
    now = time.time()
    with _lock:
        hit = _cache.get(site["table"])
        if hit and now - hit[0] < CACHE_S:
            res = copy.deepcopy(hit[1])
            res.update(cached=True, age_s=int(now - hit[0]))
            return res
    if not _slots.acquire(blocking=False):
        raise ValueError("Several diagnoses are already running. Try again in a few seconds.")
    try:
        res = _probe(site)
    finally:
        _slots.release()
    with _lock:
        _cache[site["table"]] = (time.time(), copy.deepcopy(res))
    return res
