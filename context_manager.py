#!/usr/bin/env python3
"""
Context-manager for open-webui chats
Day-1 hack – single file, no auth, no JS, no build.
"""
import sqlite3, pathlib, datetime, json, textwrap, tiktoken, bottle
from bottle import get, post, request, redirect, template, static_file, run

DB_PATH   = pathlib.Path(__file__).with_name("webui.db")          # read-only
ENCODER   = tiktoken.get_encoding("cl100k_base")                # good enough
APP       = bottle.default_app()

# ------------------------------------------------------ helpers
def token_count(text: str) -> int:
    return len(ENCODER.encode(text))

def db():
    """Open read-only connection (we will never write from this handle)."""
    return sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)

def get_chats():
    with db() as con:
        return con.execute(
            "SELECT id, title, created_at FROM chat ORDER BY created_at DESC LIMIT 50"
        ).fetchall()

def messages_with_tokens(chat_id: int):
    with db() as con:
        rows = con.execute(
            "SELECT id, role, content, created_at "
            "FROM message WHERE chat_id = ? ORDER BY created_at",
            (chat_id,),
        ).fetchall()
    return [(rid, role, txt, ts, token_count(txt)) for rid, role, txt, ts in rows]

# ------------------------------------------------------ routes
@get("/")
def index():
    return template("""
<h2>Open-WebUI context manager</h2>
<form action="/analyse" method="post">
  <label>Pick chat:
    <select name="chat_id">
      % for c in chats:
        <option value="{{c[0]}}">{{c[1] or 'untitled'}}  ({{c[2][:16]}})</option>
      % end
    </select>
  </label><br>
  <label>Token budget (input window): <input type="number" name="budget" value="50000" min="1000"></label><br>
  <input type="submit" value="Analyse">
</form>
""", chats=get_chats())

@post("/analyse")
def analyse():
    chat_id = int(request.forms.chat_id)
    budget  = int(request.forms.budget)
    msgs    = messages_with_tokens(chat_id)

    kept, tot = [], 0
    for rid, role, txt, ts, tk in reversed(msgs):          # newest first
        if tot + tk <= budget:
            kept.append((rid, role, txt[:80]+"…", ts, tk))
            tot += tk
        else:
            break
    kept.reverse()                                          # oldest first for display

    return template("""
<h3>Chat {{chat_id}} – token analysis</h3>
<p><strong>Budget:</strong> {{budget}}  –  <strong>will keep:</strong> {{tot}} tokens</p>
<table border="1">
  <tr><th>id</th><th>role</th><th>snippet</th><th>tokens</th></tr>
  % for rid, role, snip, ts, tk in kept:
    <tr><td>{{rid}}</td><td>{{role}}</td><td>{{snip}}</td><td>{{tk}}</td></tr>
  % end
</table>
<br>
<form action="/prune" method="post"
      onsubmit="return confirm('Delete the other messages?')">
  <input type="hidden" name="chat_id" value="{{chat_id}}">
  <input type="hidden" name="keep_ids" value="{{json_dumps([k[0] for k in kept])}}">
  <label>New summary text (inserted as first message):<br>
    <textarea name="summary" rows="6" cols="80"></textarea></label><br>
  <input type="submit" value="Prune & insert summary">
</form>
""", chat_id=chat_id, budget=budget, tot=tot, kept=kept,
json_dumps=json.dumps)

@post("/prune")
def prune():
    chat_id  = int(request.forms.chat_id)
    keep_ids = json.loads(request.forms.keep_ids)
    summary  = request.forms.summary.strip()

    # ---- open RW connection on a copy for safety ----
    work = DB_PATH.with_name("webui_work.db")
    work.write_bytes(DB_PATH.read_bytes())          # quick copy
    with sqlite3.connect(work) as con:
        cur = con.cursor()
        # 1.  insert summary just before the oldest kept message
        oldest_ts = cur.execute(
            "SELECT created_at FROM message WHERE id=?", (keep_ids[0],)
        ).fetchone()[0]
        new_ts = (datetime.datetime.fromisoformat(oldest_ts) -
                  datetime.timedelta(seconds=1)).isoformat(timespec='seconds')
        cur.execute(
            "INSERT INTO message(chat_id, user_id, role, content, created_at, updated_at) "
            "VALUES (?, (SELECT user_id FROM message WHERE chat_id=? LIMIT 1), 'system', ?, ?, ?)",
            (chat_id, chat_id, summary, new_ts, datetime.datetime.utcnow().isoformat(timespec='seconds'))
        )
        # 2.  delete everything except the kept ones
        cur.execute(
            f"DELETE FROM message WHERE chat_id=? AND id NOT IN ({','.join(map(str, keep_ids))})",
            (chat_id,)
        )
        con.commit()

    return template("""
<h3>Done</h3>
<p>Pruned chat {{chat_id}}.  A copy of the original DB is<br>
<code>{{orig}}</code><br>
and the new one is<br>
<code>{{work}}</code></p>
<p>Stop open-webui, replace webui.db with webui_work.db, restart.</p>
""", chat_id=chat_id, orig=DB_PATH, work=work)

# ------------------------------------------------------ static help
@get("/static/<fn>")
def static(fn):
    return static_file(fn, root=".")

if __name__ == "__main__":
    run(host="192.168.8.205", port=8081, debug=True, reloader=True)
