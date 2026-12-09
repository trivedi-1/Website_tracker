# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack
Python 3 standard library only (no pip installs). Dashboard: `dashboard.py` (stdlib `http.server`) serving a vanilla HTML/CSS/JS single-page app, with no CDN or build step. It runs on the same Linux server as the monitor scripts and reads `monitor.db` (SQLite) read-only on port 8080 behind a login.

## Users
The Triazinesoft dev/support team. They check the dashboard on laptops during the working day to spot outages on client websites and investigate them.

## Product Purpose
Website uptime monitoring for 9 client sites (Aavantika Gas: e-Notesheet, Vipatra; Godfrey Phillips: GPI corporate website, MT-MKlick, Mirror; CUGL: Customer Care Web, DPNG Admin, Admin (Old); Central Portal / mypng.gov.in). Per-site Python scripts check each site (HTTP 200 + login-API rejection or expected page text), email the result and save every run to SQLite. The dashboard turns that history into an at-a-glance view: what is up, what is down, since when, and how fast.

## Operating Context
- The monitors run on a schedule (cron) and email the recipients in `.env`; the emails deliberately hide URLs and response time (except the GPI link).
- The dashboard is internal: it shows URLs and response times.
- Data: `monitor.db`, with one table per site and identical columns (see MONITORING_DOCS.md).

## Capabilities and Constraints
- Pages: an overview of all 9 sites; 9 per-site pages in a slider (arrows, dots, keyboard, swipe); a data explorer listing all site names that loads a site's SQLite rows on click.
- Login is required. Port 8080.
- It must work on a server with no internet access (no external assets).

## Brand Commitments
- Each site's real logo is in `logos/` and is used to identify sites.
- The user asked for a "3D", very beautiful dashboard (binding visual request).

## Evidence on Hand
Real check history in `monitor.db` (a handful of rows per site so far). There's no outage history yet; don't fabricate incidents.

## Product Principles
1. Status first: up or down must be readable in one glance.
2. Truth from the data: show only what the database holds; empty states over fake numbers.
3. Investigate fast: every number leads to the underlying rows.
