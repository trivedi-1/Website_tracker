#!/usr/bin/env python3
"""Shared HTML email design for all website monitors (Python 3 standard library only).

- Each site's logo (logos/<file>.png) is embedded in the email as an inline image
  (cid:site-logo), so it shows in Gmail/Outlook without "load images" prompts.
- Table-based layout with inline styles: renders the same in Gmail, Outlook and phones.

Used by every *_monitor.py:
  html = email_template.render(...)          # build the HTML body
  email_template.attach_html(msg, html, logo) # add HTML + embedded logo to an EmailMessage
  email_template.write_preview(path, html, logo)  # dry-run preview file
"""
import html as _html
from pathlib import Path

HERE = Path(__file__).resolve().parent  # cron/shared (logos/ is here)
LOGO_DIR = HERE / "logos"
LOGO_CID = "site-logo"

GREEN, GREEN_BG, GREEN_SOFT = "#15803d", "#ecfdf3", "#bbf7d0"
RED, RED_BG, RED_SOFT = "#b91c1c", "#fef2f2", "#fecaca"
INK, MUTED, LINE, PAGE = "#0f172a", "#64748b", "#e2e8f0", "#eef2f7"
FONT = "'Segoe UI',Roboto,Helvetica,Arial,sans-serif"


def _esc(v):
    return _html.escape(str(v))



def render(*, site_name, online, checks, checked_at, link=None,
           http_code=None, logo_bg="#ffffff", org="Automated monitoring",
           logo_src=f"cid:{LOGO_CID}", intro=None, headline=None, sub=None):
    """checks: list of (title, description, passed, [(label, value), ...]).
    intro / headline / sub are optional overrides used by the dashboard's Mail draft page;
    left as None the email is exactly what the monitor scripts have always sent."""
    logo_row = "" if not logo_src else f"""<table cellpadding="0" cellspacing="0" role="presentation"><tr>
        <td align="center" style="background:{logo_bg};border:1px solid {LINE};border-radius:14px;padding:14px 22px;">
          <img src="{logo_src}" alt="{_esc(site_name)} logo" height="72"
               style="display:block;height:72px;width:auto;max-width:220px;border:0;">
        </td>
      </tr></table>"""
    accent, accent_bg, accent_soft = (GREEN, GREEN_BG, GREEN_SOFT) if online else (RED, RED_BG, RED_SOFT)
    headline_default = "All systems operational" if online else "Website is down"
    sub_default = (f"{site_name} is up and every health check passed."
           if online else
           f"{site_name} failed one or more health checks. Users may be unable to reach it. Please investigate.")
    headline = headline or headline_default
    sub = sub or sub_default
    intro_row = (f'<tr><td style="padding:0 28px 18px;font-family:{FONT};font-size:14px;color:#334155;'
                 f'line-height:1.55;">{_esc(intro).replace(chr(10), "<br>")}</td></tr>\n    ') if intro else ""
    icon = "&#10003;" if online else "&#10005;"
    passed = sum(1 for c in checks if c[2])

    def tile(label, value, color=INK, note=""):
        return f"""
        <td width="50%" valign="top" style="padding:0 6px;">
          <table width="100%" cellpadding="0" cellspacing="0" role="presentation"
                 style="background:#f8fafc;border:1px solid {LINE};border-radius:10px;">
            <tr><td style="padding:14px 12px;text-align:center;font-family:{FONT};">
              <div style="font-size:11px;letter-spacing:1px;text-transform:uppercase;color:{MUTED};">{label}</div>
              <div style="font-size:20px;font-weight:700;color:{color};margin-top:6px;">{value}</div>
              <div style="font-size:11px;color:{MUTED};margin-top:2px;">{note}&nbsp;</div>
            </td></tr>
          </table>
        </td>"""

    tiles = (tile("Status", "Online" if online else "Offline", accent, f"{passed}/{len(checks)} checks passed")
             + tile("HTTP code", http_code or "—", GREEN if http_code == 200 else RED,
                    "OK" if http_code == 200 else "Unexpected" if http_code else "No response"))

    cards = ""
    for i, (title, desc, ok, rows) in enumerate(checks, 1):
        c, bg = (GREEN, GREEN_BG) if ok else (RED, RED_BG)
        rows_html = "".join(
            f'<tr><td style="padding:6px 0;border-top:1px solid #f1f5f9;color:{MUTED};width:130px;vertical-align:top;'
            f'font-size:13px;">{_esc(k)}</td><td style="padding:6px 0;border-top:1px solid #f1f5f9;color:{INK};'
            f'font-size:13px;word-break:break-all;">{_esc(v)}</td></tr>'
            for k, v in rows)
        cards += f"""
    <tr><td style="padding:0 28px 14px;">
      <table width="100%" cellpadding="0" cellspacing="0" role="presentation"
             style="border:1px solid {LINE};border-left:4px solid {c};border-radius:10px;">
        <tr><td style="padding:16px 18px 10px;font-family:{FONT};">
          <table width="100%" cellpadding="0" cellspacing="0" role="presentation"><tr>
            <td width="34" valign="top">
              <div style="width:26px;height:26px;line-height:26px;border-radius:13px;background:{bg};color:{c};
                          text-align:center;font-size:13px;font-weight:700;">{i}</div>
            </td>
            <td valign="top">
              <div style="font-size:15px;font-weight:600;color:{INK};">{_esc(title)}</div>
              <div style="font-size:12px;color:{MUTED};margin-top:2px;">{_esc(desc)}</div>
            </td>
            <td valign="top" align="right" style="white-space:nowrap;">
              <span style="display:inline-block;background:{bg};color:{c};font-size:11px;font-weight:700;
                           letter-spacing:.5px;padding:5px 12px;border-radius:20px;">
                {'&#10003; PASSED' if ok else '&#10005; FAILED'}</span>
            </td>
          </tr></table>
        </td></tr>
        <tr><td style="padding:0 18px 12px 52px;font-family:{FONT};">
          <table width="100%" cellpadding="0" cellspacing="0" role="presentation">{rows_html}</table>
        </td></tr>
      </table>
    </td></tr>"""

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only"><title>{_esc(site_name)} status</title></head>
<body style="margin:0;padding:0;background:{PAGE};">
<div style="display:none;max-height:0;overflow:hidden;">{_esc(headline)} — {_esc(site_name)} · {_esc(checked_at)}</div>
<table width="100%" cellpadding="0" cellspacing="0" role="presentation" style="background:{PAGE};padding:28px 12px;">
<tr><td align="center">
  <table width="600" cellpadding="0" cellspacing="0" role="presentation"
         style="max-width:600px;width:100%;background:#ffffff;border-radius:16px;border:1px solid {LINE};overflow:hidden;">

    <!-- status strip -->
    <tr><td style="height:6px;line-height:6px;font-size:0;background:{accent};">&nbsp;</td></tr>

    <!-- header: logo + site -->
    <tr><td align="center" style="padding:30px 28px 18px;font-family:{FONT};">
      {logo_row}
      <div style="font-size:22px;font-weight:700;color:{INK};margin-top:16px;">{_esc(site_name)}</div>
      {f'<div style="font-size:13px;margin-top:4px;"><a href="{_esc(link)}" style="color:#2563eb;text-decoration:none;">{_esc(link)}</a></div>' if link else ''}
    </td></tr>

    {intro_row}<!-- hero status -->
    <tr><td style="padding:6px 28px 22px;">
      <table width="100%" cellpadding="0" cellspacing="0" role="presentation"
             style="background:{accent_bg};border:1px solid {accent_soft};border-radius:12px;">
        <tr><td style="padding:20px 22px;font-family:{FONT};">
          <table cellpadding="0" cellspacing="0" role="presentation"><tr>
            <td valign="middle" width="58">
              <div style="width:46px;height:46px;line-height:46px;border-radius:23px;background:{accent};color:#ffffff;
                          text-align:center;font-size:24px;font-weight:700;">{icon}</div>
            </td>
            <td valign="middle">
              <div style="font-size:20px;font-weight:700;color:{accent};">{_esc(headline)}</div>
              <div style="font-size:14px;color:#334155;margin-top:4px;line-height:1.45;">{_esc(sub)}</div>
            </td>
          </tr></table>
        </td></tr>
      </table>
    </td></tr>

    <!-- stat tiles -->
    <tr><td style="padding:0 22px 24px;">
      <table width="100%" cellpadding="0" cellspacing="0" role="presentation"><tr>{tiles}</tr></table>
    </td></tr>

    <!-- section title -->
    <tr><td style="padding:0 28px 12px;font-family:{FONT};font-size:12px;font-weight:700;letter-spacing:1.2px;
                   text-transform:uppercase;color:{MUTED};">Health checks</td></tr>
    {cards}

    <!-- checked at -->
    <tr><td style="padding:8px 28px 26px;font-family:{FONT};font-size:13px;color:{MUTED};">
      &#128339;&nbsp; Checked at <b style="color:{INK};">{_esc(checked_at)}</b>
    </td></tr>

    <!-- footer -->
    <tr><td style="background:#f8fafc;border-top:1px solid {LINE};padding:18px 28px;font-family:{FONT};
                   font-size:12px;color:#94a3b8;line-height:1.5;text-align:center;">
      {_esc(org)} &middot; {_esc(site_name)} monitor<br>
      This is an automated message. Please do not reply to this email.
    </td></tr>
  </table>
</td></tr></table>
</body></html>"""


def attach_html(msg, html_body, logo_file):
    """Add the HTML alternative to msg, with the site logo embedded as cid:site-logo."""
    msg.add_alternative(html_body, subtype="html")
    path = LOGO_DIR / logo_file
    if logo_file and path.is_file():   # websites added on the dashboard have no logo
        msg.get_payload()[-1].add_related(path.read_bytes(), maintype="image", subtype="png",
                                          cid=f"<{LOGO_CID}>", filename=path.name,
                                          disposition="inline")


def write_preview(path, html_body, logo_file):
    """Save an HTML preview that shows the logo from disk (for --dry-run)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_body.replace(f"cid:{LOGO_CID}", (LOGO_DIR / logo_file).as_uri()), encoding="utf-8")
    return path
