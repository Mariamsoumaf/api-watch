"""Settings + small helpers to talk to MySQL.

Settings come from the .env file. Every query uses %s placeholders,
so user input is never pasted into the SQL text (protects from SQL injection).
"""
import os

import mysql.connector
from dotenv import load_dotenv
from flask import g

# ---- Settings (read from .env) ----
load_dotenv()
SECRET_KEY = os.getenv("SECRET_KEY", "change-this-secret-key")
CHECKER_ON = os.getenv("CHECKER_ENABLED", "true") == "true"
DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.getenv("DB_USER", "root"),
    "password": os.getenv("DB_PASSWORD", ""),
    "database": os.getenv("DB_NAME", "api_watch"),
}


def connect():
    """A new MySQL connection (used by the background checker)."""
    return mysql.connector.connect(**DB_CONFIG)


# ---- One connection per web request ----
def get_db():
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(_error=None):
    if "db" in g:
        g.pop("db").close()


# ---- Run SQL ----
def query(sql, params=(), one=False):
    """SELECT -> a list of rows (dicts), or one row if one=True."""
    cur = get_db().cursor(dictionary=True)
    cur.execute(sql, params)
    rows = cur.fetchall()
    cur.close()
    return (rows[0] if rows else None) if one else rows


def execute(sql, params=()):
    """INSERT / UPDATE / DELETE, then save the change (commit)."""
    cur = get_db().cursor()
    cur.execute(sql, params)
    get_db().commit()
    cur.close()


def call_proc(name, args=()):
    """CALL a stored procedure -> its rows as dicts."""
    cur = get_db().cursor()
    cur.callproc(name, args)
    rows = []
    for result in cur.stored_results():
        rows = [dict(zip(result.column_names, r)) for r in result.fetchall()]
    cur.close()
    return rows


def set_current_user(user_id):
    """Tell MySQL who is working now. The audit triggers read @current_user_id."""
    cur = get_db().cursor()
    cur.execute("SET @current_user_id = %s", (user_id,))
    cur.close()
