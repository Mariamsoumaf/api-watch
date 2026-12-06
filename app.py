"""API Watch - a website & API uptime monitor (Flask + MySQL).

The 4 pages:
  1. /                Dashboard
  2. /monitors        Monitors: search, add, edit, pause, delete
  3. /monitors/<id>   Monitor details: chart, checks, incidents, maintenance
  4. /reports         Reports: JOIN searches + activity log

All SQL queries are in sql.py.
"""
import os
import re
from datetime import datetime

import mysql.connector
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

import checker
import sql
from db import CHECKER_ON, SECRET_KEY, call_proc, close_db, connect, execute, query, set_current_user

app = Flask(__name__)
app.config["SECRET_KEY"] = SECRET_KEY
app.teardown_appcontext(close_db)          # close the MySQL connection after each request


# ---------------------------------------------------------------
# Before every request: find the current user
# (a simple "Signed in as" list instead of a login page)
# ---------------------------------------------------------------
@app.before_request
def load_user():
    g.users = query(sql.ALL_USERS)
    g.db_now = query("SELECT NOW() AS now", one=True)["now"]     # database clock, for "x min ago"

    # The user saved in the session, or the first user by default
    g.user = next((u for u in g.users if u["user_id"] == session.get("user_id")), g.users[0])
    session["user_id"] = g.user["user_id"]

    # Tell MySQL who is working now, so the audit triggers can save it
    set_current_user(g.user["user_id"])


@app.post("/switch-user")
def switch_user():
    session["user_id"] = int(request.form["user_id"])
    return go_back()


# ---------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------
def go_back(default="dashboard", **kwargs):
    """Return to the page the user came from."""
    return redirect(request.referrer or url_for(default, **kwargs))


def get_role(monitor_id):
    """'owner', 'viewer' or None (not a member) for the current user."""
    row = query(sql.USER_ROLE, (monitor_id, g.user["user_id"]), one=True)
    return row["role"] if row else None


def is_owner(monitor_id):
    """Only owners can change a monitor. Viewers get an error message."""
    role = get_role(monitor_id)
    if role is None:
        abort(404)
    if role != "owner":
        flash("Only project owners can change monitors.", "error")
    return role == "owner"


def has_letters(text):
    """True if the text has at least one letter. "12345" -> False."""
    return bool(re.search(r"[A-Za-z]", text or ""))


def read_monitor_form():
    """Read the add / edit form and check the values."""
    name = request.form.get("name", "").strip()
    url = request.form.get("url", "").strip()
    interval = request.form.get("interval_sec", "")
    interval = int(interval) if interval.isdigit() else 0

    errors = []
    if not has_letters(name):
        errors.append("The name must contain letters, not only numbers (e.g. not 12345).")
    if not url.startswith(("http://", "https://")):
        errors.append("URL must start with http:// or https://")
    if not 30 <= interval <= 3600:
        errors.append("Interval must be between 30 and 3600 seconds.")
    for e in errors:
        flash(e, "error")
    return name, url, interval, not errors


# ---------------------------------------------------------------
# Template helpers (used inside the HTML files)
# ---------------------------------------------------------------
@app.template_filter("ago")
def time_ago(value):
    """2026-11-18 14:05 -> '3 min ago'"""
    if not value:
        return "never"
    s = max(0, int((g.db_now - value).total_seconds()))
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{s // 60} min ago"
    return f"{s // 3600} h ago" if s < 86400 else f"{s // 86400} d ago"


@app.template_filter("duration")
def duration(minutes):
    """130 -> '2 h 10 min'"""
    if minutes is None:
        return "-"
    m = int(minutes)
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h {m % 60} min" if m < 1440 else f"{m // 1440} d {m % 1440 // 60} h"


@app.template_global()
def monitor_state(m):
    """The color of a monitor: paused / maintenance / pending / up / down."""
    if not m["is_active"]:
        return "paused"
    if m["in_maintenance"]:
        return "maintenance"
    if m["is_up"] is None:
        return "pending"                # no check yet
    return "up" if m["is_up"] else "down"


# ---------------------------------------------------------------
# PAGE 1: Dashboard
# ---------------------------------------------------------------
@app.get("/")
def dashboard():
    uid = g.user["user_id"]
    stats = call_proc("get_user_dashboard", (uid,))[0]          # stored procedure
    return render_template(
        "dashboard.html", active="dashboard", stats=stats,
        uptime=query(sql.AVG_UPTIME, (uid,), one=True),
        monitors=query(sql.MONITORS + " ORDER BY p.name, m.name", (uid,)),
        open_incidents=query(sql.OPEN_INCIDENTS, (uid,)),
        alerts=query(sql.MY_ALERTS, (uid,)),
        maintenance=query(sql.NEXT_MAINTENANCE, (uid,)))


# ---------------------------------------------------------------
# PAGE 2: Monitors (search + filters)
# ---------------------------------------------------------------
@app.get("/monitors")
def monitors():
    uid = g.user["user_id"]
    f = {k: request.args.get(k, "").strip() for k in ("q", "project", "state")}

    # Start from the base query, then add one condition for each filter
    q, params = sql.MONITORS, [uid]
    if f["q"]:
        q += " AND (m.name LIKE %s OR m.url LIKE %s)"
        params += [f"%{f['q']}%"] * 2
    if f["project"].isdigit():
        q += " AND p.project_id = %s"
        params.append(f["project"])
    q += sql.STATE_FILTERS.get(f["state"], "") + " ORDER BY p.name, m.name"

    projects = query(sql.MY_PROJECTS, (uid,))
    return render_template(
        "monitors.html", active="monitors", filters=f,
        monitors=query(q, params), projects=projects,
        owner_projects=[p for p in projects if p["role"] == "owner"])


# ---------------------------------------------------------------
# Monitor actions: add, edit, pause/resume, delete, check now
# (every change is saved in activity_log by the database triggers)
# ---------------------------------------------------------------
@app.post("/monitors/add")
def add_monitor():
    name, url, interval, ok = read_monitor_form()
    project_id = request.form.get("project_id", "")
    owner_of = [str(p["project_id"]) for p in query(sql.MY_PROJECTS, (g.user["user_id"],))
                if p["role"] == "owner"]

    if project_id not in owner_of:
        flash("You can only add monitors to your own projects.", "error")
    elif ok:
        try:
            execute(sql.ADD_MONITOR, (project_id, name, url, interval))
            flash(f"Monitor '{name}' added. The first check will run soon.", "success")
        except mysql.connector.IntegrityError:          # UNIQUE (project_id, url)
            flash("This URL is already monitored in this project.", "error")
    return redirect(url_for("monitors"))


@app.post("/monitors/<int:monitor_id>/edit")
def edit_monitor(monitor_id):
    if is_owner(monitor_id):
        name, url, interval, ok = read_monitor_form()
        if ok:
            try:
                execute(sql.EDIT_MONITOR, (name, url, interval, monitor_id))
                flash("Monitor updated.", "success")
            except mysql.connector.IntegrityError:
                flash("This URL is already monitored in this project.", "error")
    return go_back("monitors")


@app.post("/monitors/<int:monitor_id>/toggle")
def toggle_monitor(monitor_id):
    if is_owner(monitor_id):
        execute(sql.TOGGLE_MONITOR, (monitor_id,))
        flash("Monitor status changed.", "success")
    return go_back("monitors")


@app.post("/monitors/<int:monitor_id>/delete")
def delete_monitor(monitor_id):
    if is_owner(monitor_id):
        execute(sql.DELETE_MONITOR, (monitor_id,))
        flash("Monitor deleted with all its checks and incidents.", "success")
    return redirect(url_for("monitors"))


@app.post("/monitors/<int:monitor_id>/check")
def check_now(monitor_id):
    """Check the URL right now (the triggers open / close incidents)."""
    if get_role(monitor_id) is None:
        abort(404)
    url = query(sql.MONITOR_URL, (monitor_id,), one=True)["url"]
    conn = connect()
    try:
        is_up = checker.save_check(conn, monitor_id, url)
    finally:
        conn.close()
    flash(f"Check done: the URL is {'UP' if is_up else 'DOWN'}.", "success" if is_up else "error")
    return go_back("monitor_detail", monitor_id=monitor_id)


# ---------------------------------------------------------------
# Maintenance windows: planned downtime = no incidents, no alerts
# ---------------------------------------------------------------
@app.post("/monitors/<int:monitor_id>/maintenance")
def add_maintenance(monitor_id):
    if is_owner(monitor_id):
        try:
            # The form sends times like "2026-12-20T02:00"
            start = datetime.strptime(request.form["starts_at"], "%Y-%m-%dT%H:%M")
            end = datetime.strptime(request.form["ends_at"], "%Y-%m-%dT%H:%M")
            reason = request.form["reason"].strip()[:255]
            if not has_letters(reason):
                raise ValueError("bad reason")
            execute(sql.ADD_WINDOW, (monitor_id, g.user["user_id"], start, end, reason))
            flash("Maintenance scheduled. No incidents or alerts during this time.", "success")
        except (KeyError, ValueError):
            flash("Please choose a start and an end time, and write a reason with letters.", "error")
        except mysql.connector.Error:               # CHECK (ends_at > starts_at) in MySQL
            flash("The end time must be after the start time.", "error")
    return redirect(url_for("monitor_detail", monitor_id=monitor_id))


@app.post("/maintenance/<int:window_id>/delete")
def delete_maintenance(window_id):
    w = query(sql.WINDOW_MONITOR, (window_id,), one=True) or abort(404)
    if is_owner(w["monitor_id"]):
        execute(sql.DELETE_WINDOW, (window_id,))
        flash("Maintenance window removed.", "success")
    return redirect(url_for("monitor_detail", monitor_id=w["monitor_id"]))


# ---------------------------------------------------------------
# PAGE 3: Monitor details
# ---------------------------------------------------------------
@app.get("/monitors/<int:monitor_id>")
def monitor_detail(monitor_id):
    m = query(sql.MONITORS + " AND m.monitor_id = %s",
              (g.user["user_id"], monitor_id), one=True) or abort(404)
    checks = query(sql.LAST_CHECKS, (monitor_id,))

    # Data for the chart: oldest check first, a failed check with no reply = 0 ms
    old_first = checks[::-1]
    chart_data = {
        "labels": [c["checked_at"].strftime("%d %b %H:%M") for c in old_first],
        "values": [c["response_ms"] or 0 for c in old_first],
        "up": [bool(c["is_up"]) for c in old_first],
    }
    return render_template(
        "monitor_detail.html", active="monitors", m=m, checks=checks, chart_data=chart_data,
        stats=query(sql.MONITOR_UPTIME, (monitor_id,), one=True),
        incidents=query(sql.MONITOR_INCIDENTS, (monitor_id,)),
        windows=query(sql.MONITOR_WINDOWS, (monitor_id,)))


# ---------------------------------------------------------------
# PAGE 4: Reports
# ---------------------------------------------------------------
@app.get("/reports")
def reports():
    uid = g.user["user_id"]

    # 1) Search form for checks: add one condition for each filter
    f = {k: request.args.get(k, "").strip() for k in ("q", "date_from", "date_to")}
    f["only_failed"] = request.args.get("only_failed", "1")
    q, params = sql.SEARCH_CHECKS, [uid]
    if f["q"]:
        q += " AND (m.name LIKE %s OR p.name LIKE %s OR c.error_message LIKE %s)"
        params += [f"%{f['q']}%"] * 3
    if f["date_from"]:
        q += " AND c.checked_at >= %s"
        params.append(f["date_from"])
    if f["date_to"]:
        q += " AND c.checked_at < %s + INTERVAL 1 DAY"
        params.append(f["date_to"])
    if f["only_failed"] == "1":
        q += " AND c.is_up = FALSE"
    q += " ORDER BY c.checked_at DESC LIMIT 100"

    # 2) Activity log, with an optional INSERT / UPDATE / DELETE filter
    log_action = request.args.get("log_action", "")
    log_q, log_params = sql.ACTIVITY_LOG, [uid]
    if log_action in ("INSERT", "UPDATE", "DELETE"):
        log_q += " AND l.action = %s"
        log_params.append(log_action)
    log_q += " ORDER BY l.created_at DESC, l.log_id DESC LIMIT 50"

    return render_template(
        "reports.html", active="reports", f=f, log_action=log_action,
        results=query(q, params),
        activity=query(log_q, log_params),
        uptime=query(sql.UPTIME_REPORT, (uid,)),
        most_incidents=query(sql.MOST_INCIDENTS, (uid,)),
        team=query(sql.TEAM, (uid,)))


@app.errorhandler(404)
def not_found(_e):
    flash("Page not found, or you are not a member of this project.", "error")
    return redirect(url_for("dashboard"))


# ---------------------------------------------------------------
# Start the app (and the background checker)
# ---------------------------------------------------------------
if __name__ == "__main__":
    debug = os.getenv("FLASK_DEBUG", "true").lower() == "true"
    # In debug mode Flask starts twice; run the checker only in the real process
    if CHECKER_ON and (not debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true"):
        checker.start_checker()
    app.run(debug=debug, port=int(os.getenv("PORT", "5000")))
