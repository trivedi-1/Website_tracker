"""Shared list of the monitored websites (used by the dashboard).

Each built-in entry matches one *_monitor.py script and one table in monitor.db.
Websites added on the dashboard's "Add website" page are read from monitor.db and share
custom_monitor.py; refresh() puts them in SITES / BY_TABLE (changed in place, so every
module that imported them sees the new list).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cron" / "shared"))
import monitor_db
import site_logo

SITES = [
    {"table": "e_notesheet", "name": "e-Notesheet Portal", "org": "Aavantika Gas",
     "url": "https://e-notesheet.aavantikagas.com/", "logo": "aavantika.png",
     "logo_bg": "#ffffff", "check": "login", "script": "portal_monitor.py"},
    {"table": "vipatra", "name": "Vipatra Portal", "org": "Aavantika Gas",
     "url": "https://vipatra.aavantikagas.com/", "logo": "aavantika.png",
     "logo_bg": "#ffffff", "check": "login", "script": "vipatra_monitor.py"},
    {"table": "gpi_website", "name": "GPI Corporate Website", "org": "Godfrey Phillips",
     "url": "https://www.godfreyphillips.co.in/", "logo": "gpi.png",
     "logo_bg": "#1e293b", "check": "content", "script": "gpi_website_monitor.py"},
    {"table": "mt_mklick", "name": "MT-MKlick", "org": "Godfrey Phillips",
     "url": "https://sfamt.godfreyphillips.co.in/#/", "logo": "mt_mklick.png",
     "logo_bg": "#ffffff", "check": "login", "script": "mt_mklick_monitor.py"},
    {"table": "mirror", "name": "Mirror", "org": "Godfrey Phillips",
     "url": "https://secondarysales.godfreyphillips.co.in/#/signin", "logo": "mirror.png",
     "logo_bg": "#0f172a", "check": "login", "script": "mirror_monitor.py"},
    {"table": "central_portal", "name": "Central Portal", "org": "PNG Portal",
     "url": "https://mypng.gov.in/", "logo": "central_portal.png",
     "logo_bg": "#ffffff", "check": "content", "script": "central_portal_monitor.py"},
    {"table": "cugl_customer_care", "name": "CUGL Customer Care Web", "org": "Central U.P. Gas",
     "url": "https://dpngweb.cugl.co.in/", "logo": "cugl.png",
     "logo_bg": "#ffffff", "check": "login", "script": "cugl_customer_care_monitor.py"},
    {"table": "cugl_dpng_admin", "name": "CUGL DPNG Admin", "org": "Central U.P. Gas",
     "url": "https://dpng.cugl.co.in:8443/", "logo": "cugl.png",
     "logo_bg": "#ffffff", "check": "login", "script": "cugl_dpng_admin_monitor.py"},
    {"table": "cugl_old_admin", "name": "CUGL Admin (Old)", "org": "Central U.P. Gas",
     "url": "https://online.cugl.co.in/cugl#/login", "logo": "cugl_old.png",
     "logo_bg": "#ffffff", "check": "login", "script": "cugl_old_admin_monitor.py"},
    {"table": "afi_gold", "name": "AFI Gold", "org": "Ayaan Finserv",
     "url": "https://afigold.in/#/login", "logo": "afi_gold.png",
     "logo_bg": "#ffffff", "check": "login", "script": "afi_gold_monitor.py"},
    {"table": "kavach", "name": "Kavach", "org": "Crompton",
     "url": "https://kavach.crompton.co.in/", "logo": "kavach.png",
     "logo_bg": "#ffffff", "check": "login", "script": "kavach_monitor.py"},
    {"table": "kavach_admin", "name": "Kavach Admin", "org": "Crompton",
     "url": "https://kavach.crompton.co.in/admin/", "logo": "kavach_admin.png",
     "logo_bg": "#ffffff", "check": "login", "script": "kavach_admin_monitor.py"},
]

BUILTIN = tuple(SITES)
BY_TABLE = {s["table"]: s for s in SITES}


def refresh(db_path=None):
    added = [{"table": c["table"], "name": c["name"], "org": c["org"], "url": c["url"], "logo": site_logo.find(c["table"]),
              "logo_bg": "#ffffff" if site_logo.find(c["table"]) else "#1d4ed8", "check": "login" if c["login_url"] else "content",
              "script": "custom_monitor.py", "args": ["--site", c["table"]], "custom": True,
              "expect_text": c["expect_text"] or "", "login_url": c["login_url"] or "",
              "login_expect": c["login_expect"] or ""} for c in monitor_db.custom_sites(db_path)]
    SITES[:] = list(BUILTIN) + added
    now = {s["table"]: s for s in SITES}
    BY_TABLE.update(now)
    for gone in [t for t in BY_TABLE if t not in now]:
        BY_TABLE.pop(gone, None)
