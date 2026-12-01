"""Storage for trades, daily journal and settings.
Two backends with the same methods:
  * SupabaseStore - permanent cloud database (use this on Streamlit Cloud)
  * SQLiteStore   - local file trading.db (fine on your own computer; WIPED on Streamlit Cloud reboots)
Every row carries a user_id. It is fixed to "me" for now. When you add sign-up for friends,
pass the logged-in user's id instead and the rest of the code does not change."""
import base64
import json
import sqlite3

import requests

USER = "me"
TRADE_FIELDS = ("date", "instrument", "direction", "qty", "entry", "stop", "target",
                "exit", "setup", "mistake", "notes", "context")

SUPABASE_SQL = """
create table trades (
  id bigint generated always as identity primary key,
  user_id text not null default 'me',
  date date not null, instrument text not null, direction text not null,
  qty numeric not null, entry numeric not null, stop numeric, target numeric, exit numeric,
  setup text, mistake text, notes text, context jsonb,
  created_at timestamptz default now());
create table journal (
  user_id text not null default 'me', date date not null,
  plan text, review text, checklist jsonb, primary key (user_id, date));
create table settings (
  user_id text not null default 'me', key text not null, value jsonb,
  primary key (user_id, key));
alter table trades enable row level security;
alter table journal enable row level security;
alter table settings enable row level security;
"""


def _clean(d):
    return {k: d.get(k) for k in TRADE_FIELDS if k in d}


class SQLiteStore:
    name = "Local SQLite file"
    ephemeral_on_cloud = True

    def __init__(self, path="trading.db"):
        self.path = path
        conn = sqlite3.connect(path)
        conn.executescript("""
        create table if not exists trades (id integer primary key autoincrement,
          user_id text, date text, instrument text, direction text, qty real, entry real,
          stop real, target real, exit real, setup text, mistake text, notes text, context text);
        create table if not exists journal (user_id text, date text, plan text, review text,
          checklist text, primary key (user_id, date));
        create table if not exists settings (user_id text, key text, value text,
          primary key (user_id, key));""")
        conn.commit()
        conn.close()

    def _run(self, sql, args=(), fetch=False):
        conn = sqlite3.connect(self.path)
        try:
            conn.row_factory = sqlite3.Row
            cur = conn.execute(sql, args)
            rows = [dict(r) for r in cur.fetchall()] if fetch else None
            conn.commit()
            return rows
        finally:
            conn.close()

    def trades_list(self):
        rows = self._run("select * from trades where user_id=? order by date desc, id desc",
                         (USER,), fetch=True)
        for r in rows:
            r["context"] = json.loads(r["context"]) if r.get("context") else {}
        return rows

    def trade_add(self, d):
        d = _clean(d)
        d["context"] = json.dumps(d.get("context") or {})
        cols = list(d)
        self._run(f"insert into trades (user_id,{','.join(cols)}) values (?,{','.join('?' * len(cols))})",
                  (USER, *[d[c] for c in cols]))

    def trade_update(self, trade_id, fields):
        f = _clean(fields)
        if not f:
            return
        if "context" in f:
            f["context"] = json.dumps(f["context"] or {})
        sets = ",".join(f"{k}=?" for k in f)
        self._run(f"update trades set {sets} where id=? and user_id=?",
                  (*f.values(), trade_id, USER))

    def trade_delete(self, trade_id):
        self._run("delete from trades where id=? and user_id=?", (trade_id, USER))

    def journal_get(self, date):
        rows = self._run("select * from journal where user_id=? and date=?", (USER, date), fetch=True)
        if not rows:
            return {}
        r = rows[0]
        r["checklist"] = json.loads(r["checklist"]) if r.get("checklist") else {}
        return r

    def journal_save(self, date, plan, review, checklist):
        self._run("""insert into journal (user_id,date,plan,review,checklist) values (?,?,?,?,?)
                     on conflict(user_id,date) do update set plan=excluded.plan,
                     review=excluded.review, checklist=excluded.checklist""",
                  (USER, date, plan, review, json.dumps(checklist)))

    def setting_get(self, key, default=None):
        rows = self._run("select value from settings where user_id=? and key=?", (USER, key), fetch=True)
        return json.loads(rows[0]["value"]) if rows else default

    def setting_set(self, key, value):
        self._run("""insert into settings (user_id,key,value) values (?,?,?)
                     on conflict(user_id,key) do update set value=excluded.value""",
                  (USER, key, json.dumps(value)))


def _key_problem(key):
    """Return a plain-English message if the key can't be the right kind, else None."""
    if not key:
        return "SUPABASE_SERVICE_KEY is empty in Secrets."
    if key.startswith("sb_publishable_"):
        return ("SUPABASE_SERVICE_KEY holds the PUBLISHABLE key. Use the secret key "
                "(starts with sb_secret_) from Project Settings > API Keys.")
    if key.startswith("eyJ"):
        try:
            part = key.split(".")[1]
            role = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("role")
            if role == "anon":
                return ("SUPABASE_SERVICE_KEY holds the public 'anon' key. Use the service_role "
                        "key, or better, a secret key (sb_secret_...).")
        except Exception:
            pass
    elif not key.startswith("sb_secret_"):
        return "SUPABASE_SERVICE_KEY doesn't look like a Supabase secret key (sb_secret_... or eyJ...)."
    return None


class SupabaseStore:
    name = "Supabase (cloud database)"
    ephemeral_on_cloud = False

    def __init__(self, url, service_key):
        key = (service_key or "").strip()
        self.base = url.strip().rstrip("/") + "/rest/v1/"
        self.key_problem = _key_problem(key)
        self.h = {"apikey": key, "Content-Type": "application/json"}
        # Legacy JWT keys (eyJ...) go in both headers. New sb_secret_ keys are NOT JWTs and
        # must be sent in the apikey header only, or Supabase treats the request as 'anon'.
        if key.startswith("eyJ"):
            self.h["Authorization"] = f"Bearer {key}"

    def _req(self, method, table, params=None, body=None, prefer=None):
        if self.key_problem:
            raise RuntimeError(self.key_problem)
        h = dict(self.h)
        if prefer:
            h["Prefer"] = prefer
        r = requests.request(method, self.base + table, headers=h, params=params,
                             json=body, timeout=15)
        if not r.ok:
            raise RuntimeError(f"Supabase {r.status_code}: {r.text[:200]}")
        return r.json() if r.text else None

    def trades_list(self):
        rows = self._req("GET", "trades", {"user_id": f"eq.{USER}", "select": "*",
                                           "order": "date.desc,id.desc"})
        for r in rows:
            r["context"] = r.get("context") or {}
        return rows

    def trade_add(self, d):
        self._req("POST", "trades", body={**_clean(d), "user_id": USER}, prefer="return=minimal")

    def trade_update(self, trade_id, fields):
        f = _clean(fields)
        if f:
            self._req("PATCH", "trades", {"id": f"eq.{trade_id}", "user_id": f"eq.{USER}"},
                      body=f, prefer="return=minimal")

    def trade_delete(self, trade_id):
        self._req("DELETE", "trades", {"id": f"eq.{trade_id}", "user_id": f"eq.{USER}"})

    def journal_get(self, date):
        rows = self._req("GET", "journal", {"user_id": f"eq.{USER}", "date": f"eq.{date}",
                                            "select": "*"})
        if not rows:
            return {}
        rows[0]["checklist"] = rows[0].get("checklist") or {}
        return rows[0]

    def journal_save(self, date, plan, review, checklist):
        self._req("POST", "journal", {"on_conflict": "user_id,date"},
                  body={"user_id": USER, "date": date, "plan": plan, "review": review,
                        "checklist": checklist},
                  prefer="resolution=merge-duplicates,return=minimal")

    def setting_get(self, key, default=None):
        rows = self._req("GET", "settings", {"user_id": f"eq.{USER}", "key": f"eq.{key}",
                                             "select": "value"})
        return rows[0]["value"] if rows else default

    def setting_set(self, key, value):
        self._req("POST", "settings", {"on_conflict": "user_id,key"},
                  body={"user_id": USER, "key": key, "value": value},
                  prefer="resolution=merge-duplicates,return=minimal")


def make_store(url=None, service_key=None):
    if url and service_key:
        return SupabaseStore(url, service_key)
    return SQLiteStore()
