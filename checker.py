"""Background checker: every 20 seconds, check the monitors that are due.

It only INSERTs a row into `checks`. The database triggers do the rest:
open / close incidents and create alerts.
"""
import threading
import time

import requests

from db import connect

# Active monitors whose last check is older than their interval
DUE_MONITORS = """
SELECT m.monitor_id, m.url FROM monitors m
LEFT JOIN (SELECT monitor_id, MAX(checked_at) AS last FROM checks GROUP BY monitor_id) c
       ON c.monitor_id = m.monitor_id
WHERE m.is_active AND (c.last IS NULL OR c.last <= NOW() - INTERVAL m.interval_sec SECOND)"""

SAVE_CHECK = """
INSERT INTO checks (monitor_id, checked_at, status_code, response_ms, is_up, error_message)
VALUES (%s, NOW(), %s, %s, %s, %s)"""


def check_url(url):
    """Visit the URL like a browser -> (status code, time in ms, is it up?, error)."""
    start = time.time()
    try:
        r = requests.get(url, timeout=20, headers={"User-Agent": "APIWatch"})
        up = r.status_code < 400                          # 2xx and 3xx = working
        return r.status_code, int((time.time() - start) * 1000), up, "OK" if up else f"HTTP {r.status_code}"
    except requests.Timeout:
        return 0, 0, False, "Timeout after 20s"            # 0 = no answer (no NULL)
    except requests.RequestException:
        return 0, 0, False, "Connection failed"


def save_check(conn, monitor_id, url):
    """Check one URL and save the result. Returns True if it is up."""
    result = check_url(url)
    cur = conn.cursor()
    cur.execute(SAVE_CHECK, (monitor_id, *result))
    conn.commit()
    cur.close()
    return result[2]


def loop():
    while True:
        try:
            conn = connect()
            cur = conn.cursor()
            cur.execute(DUE_MONITORS)
            for monitor_id, url in cur.fetchall():
                save_check(conn, monitor_id, url)
            conn.close()
        except Exception as e:                            # keep running if MySQL is down
            print("[checker] error:", e)
        time.sleep(20)


def start_checker():
    threading.Thread(target=loop, daemon=True).start()
    print("[checker] started, runs every 20s")
