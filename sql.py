"""All SQL queries of the website, in one place.

app.py only calls these queries by name.
%s is a placeholder: the real value is sent separately (protects from SQL injection).
"""

# =====================================================
# Users and roles
# =====================================================

# All users, for the "Signed in as" list
ALL_USERS = "SELECT user_id, full_name FROM users ORDER BY user_id"

# Role of a user on the project of a monitor: 'owner', 'viewer' or nothing
USER_ROLE = """
SELECT pm.role FROM monitors m
JOIN project_members pm ON pm.project_id = m.project_id
WHERE m.monitor_id = %s AND pm.user_id = %s"""

# Projects of a user (used in the filters and in the "Add monitor" form)
MY_PROJECTS = """
SELECT p.project_id, p.name, pm.role
FROM projects p
JOIN project_members pm ON pm.project_id = p.project_id
WHERE pm.user_id = %s ORDER BY p.name"""


# =====================================================
# Monitors
# =====================================================

# Every monitor of a user + its LAST check + "is it in maintenance now?"
# (4 tables: monitors, projects, project_members, checks)
MONITORS = """
SELECT m.monitor_id, m.name, m.url, m.interval_sec, m.is_active,
       p.project_id, p.name AS project_name, pm.role,
       lc.is_up, lc.status_code, lc.response_ms, lc.checked_at,
       EXISTS (SELECT 1 FROM maintenance_windows w
               WHERE w.monitor_id = m.monitor_id
                 AND NOW() BETWEEN w.starts_at AND w.ends_at) AS in_maintenance
FROM monitors m
JOIN projects p         ON p.project_id = m.project_id
JOIN project_members pm ON pm.project_id = p.project_id AND pm.user_id = %s
LEFT JOIN checks lc     ON lc.check_id = (SELECT c.check_id FROM checks c
                                          WHERE c.monitor_id = m.monitor_id
                                          ORDER BY c.checked_at DESC, c.check_id DESC
                                          LIMIT 1)
WHERE 1 = 1"""

# Extra conditions for the "state" filter on the Monitors page
STATE_FILTERS = {
    "up":          " AND m.is_active AND lc.is_up = TRUE",
    "down":        " AND m.is_active AND lc.is_up = FALSE",
    "paused":      " AND NOT m.is_active",
    "maintenance": """ AND m.is_active AND EXISTS (SELECT 1 FROM maintenance_windows w
                        WHERE w.monitor_id = m.monitor_id
                          AND NOW() BETWEEN w.starts_at AND w.ends_at)""",
}

# CRUD on monitors (the audit triggers log each one automatically)
ADD_MONITOR    = "INSERT INTO monitors (project_id, name, url, interval_sec) VALUES (%s, %s, %s, %s)"
EDIT_MONITOR   = "UPDATE monitors SET name = %s, url = %s, interval_sec = %s WHERE monitor_id = %s"
TOGGLE_MONITOR = "UPDATE monitors SET is_active = NOT is_active WHERE monitor_id = %s"
DELETE_MONITOR = "DELETE FROM monitors WHERE monitor_id = %s"   # CASCADE deletes its checks too
MONITOR_URL    = "SELECT url FROM monitors WHERE monitor_id = %s"


# =====================================================
# Dashboard
# =====================================================

# Average uptime of my monitors (uses the VIEW)
AVG_UPTIME = """
SELECT ROUND(AVG(v.uptime_percent), 2) AS avg_uptime
FROM v_monitor_uptime v
JOIN monitors m         ON m.monitor_id = v.monitor_id
JOIN project_members pm ON pm.project_id = m.project_id
WHERE pm.user_id = %s"""

# Incidents that are still open in my projects
OPEN_INCIDENTS = """
SELECT m.monitor_id, m.name AS monitor_name, p.name AS project_name,
       TIMESTAMPDIFF(MINUTE, i.started_at, NOW()) AS minutes_down
FROM incidents i
JOIN monitors m         ON m.monitor_id = i.monitor_id
JOIN projects p         ON p.project_id = m.project_id
JOIN project_members pm ON pm.project_id = p.project_id
WHERE i.status = 'open' AND pm.user_id = %s
ORDER BY i.started_at"""

# My last 6 alerts
MY_ALERTS = """
SELECT a.channel, a.sent_at, m.name AS monitor_name, p.name AS project_name
FROM alerts a
JOIN incidents i ON i.incident_id = a.incident_id
JOIN monitors m  ON m.monitor_id  = i.monitor_id
JOIN projects p  ON p.project_id  = m.project_id
WHERE a.user_id = %s
ORDER BY a.sent_at DESC, a.alert_id DESC LIMIT 6"""

# Maintenance that is happening now or is coming soon
NEXT_MAINTENANCE = """
SELECT w.starts_at, w.ends_at, w.reason, m.monitor_id, m.name AS monitor_name,
       (NOW() BETWEEN w.starts_at AND w.ends_at) AS is_now
FROM maintenance_windows w
JOIN monitors m         ON m.monitor_id = w.monitor_id
JOIN project_members pm ON pm.project_id = m.project_id
WHERE pm.user_id = %s AND w.ends_at >= NOW()
ORDER BY w.starts_at LIMIT 5"""


# =====================================================
# Monitor details page
# =====================================================

MONITOR_UPTIME = "SELECT * FROM v_monitor_uptime WHERE monitor_id = %s"

LAST_CHECKS = """
SELECT checked_at, status_code, response_ms, is_up, error_message
FROM checks WHERE monitor_id = %s
ORDER BY checked_at DESC, check_id DESC LIMIT 50"""

# Incidents of one monitor + how many alerts each one sent
MONITOR_INCIDENTS = """
SELECT i.incident_id, i.started_at, i.resolved_at, i.status,
       TIMESTAMPDIFF(MINUTE, i.started_at, IF(i.status = 'open', NOW(), i.resolved_at)) AS minutes,
       COUNT(a.alert_id) AS alerts_sent
FROM incidents i
LEFT JOIN alerts a ON a.incident_id = i.incident_id
WHERE i.monitor_id = %s
GROUP BY i.incident_id, i.started_at, i.resolved_at, i.status
ORDER BY i.started_at DESC"""


# =====================================================
# Maintenance windows
# =====================================================

MONITOR_WINDOWS = """
SELECT w.window_id, w.starts_at, w.ends_at, w.reason,
       COALESCE(u.full_name, '-') AS created_by_name,
       CASE WHEN NOW() < w.starts_at THEN 'upcoming'
            WHEN NOW() > w.ends_at   THEN 'finished'
            ELSE 'active' END AS state
FROM maintenance_windows w
LEFT JOIN users u ON u.user_id = w.created_by
WHERE w.monitor_id = %s
ORDER BY w.starts_at DESC"""

ADD_WINDOW = """
INSERT INTO maintenance_windows (monitor_id, created_by, starts_at, ends_at, reason)
VALUES (%s, %s, %s, %s, %s)"""

WINDOW_MONITOR = "SELECT monitor_id FROM maintenance_windows WHERE window_id = %s"
DELETE_WINDOW  = "DELETE FROM maintenance_windows WHERE window_id = %s"


# =====================================================
# Reports page
# =====================================================

# Uptime of my monitors, worst first (uses the VIEW)
UPTIME_REPORT = """
SELECT v.* FROM v_monitor_uptime v
JOIN monitors m         ON m.monitor_id = v.monitor_id
JOIN project_members pm ON pm.project_id = m.project_id
WHERE pm.user_id = %s
ORDER BY v.uptime_percent IS NULL, v.uptime_percent"""

# Which monitor had the most incidents and the longest downtime
MOST_INCIDENTS = """
SELECT m.name AS monitor_name, p.name AS project_name,
       COUNT(i.incident_id) AS total_incidents,
       COALESCE(SUM(TIMESTAMPDIFF(MINUTE, i.started_at,
                    IF(i.status = 'open', NOW(), i.resolved_at))), 0) AS total_minutes
FROM monitors m
JOIN projects p         ON p.project_id = m.project_id
JOIN project_members pm ON pm.project_id = p.project_id AND pm.user_id = %s
LEFT JOIN incidents i   ON i.monitor_id = m.monitor_id
GROUP BY m.monitor_id, m.name, p.name
ORDER BY total_incidents DESC, total_minutes DESC"""

# Members of every project I am in
TEAM = """
SELECT p.name AS project_name, u.full_name, u.email, pm.role
FROM project_members pm
JOIN projects p ON p.project_id = pm.project_id
JOIN users u    ON u.user_id    = pm.user_id
WHERE pm.project_id IN (SELECT project_id FROM project_members WHERE user_id = %s)
ORDER BY p.name, pm.role, u.full_name"""

# Search in all checks (5 tables). app.py adds the filters.
SEARCH_CHECKS = """
SELECT c.checked_at, c.status_code, c.is_up, c.error_message,
       m.monitor_id, m.name AS monitor_name, p.name AS project_name,
       u.full_name AS owner_name
FROM checks c
JOIN monitors m         ON m.monitor_id = c.monitor_id
JOIN projects p         ON p.project_id = m.project_id
JOIN users u            ON u.user_id    = p.owner_id
JOIN project_members pm ON pm.project_id = p.project_id AND pm.user_id = %s
WHERE 1 = 1"""

# Activity log (written by the audit triggers). app.py can add an action filter.
ACTIVITY_LOG = """
SELECT l.created_at, l.action, l.monitor_name, l.details,
       COALESCE(u.full_name, 'Workbench') AS done_by,        -- user_id 0 = Workbench
       p.name AS project_name
FROM activity_log l
LEFT JOIN users u    ON u.user_id    = l.user_id
LEFT JOIN projects p ON p.project_id = l.project_id
WHERE l.project_id IN (SELECT project_id FROM project_members WHERE user_id = %s)"""
