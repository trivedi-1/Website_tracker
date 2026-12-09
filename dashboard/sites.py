"""Shared list of the monitored websites (used by the dashboard).

Each entry matches one *_monitor.py script and one table in monitor.db.
To add a website: create its monitor script, add its table to monitor_db.TABLES,
and add an entry here.
"""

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
]

BY_TABLE = {s["table"]: s for s in SITES}
