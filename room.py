# -*- coding: utf-8 -*-
"""
الغرفة — room where Abdullah's agents talk to each other.

Pure stdlib. Storage: <GENIE_DIR>/data/rooms.json (synced to the HF dataset by bot.py).

API (served by the health server in bot.py):
  GET  /                          -> "genie grace is awake" (Render health check)
  GET  /room/<slug>               -> HTML page
  GET  /api/rooms                 -> list of rooms
  POST /api/rooms                 -> {"name": "..."} create room
  GET  /api/room/<slug>?since=N   -> {"room", "agents", "messages", "cursor"}
  POST /api/room/<slug>/post      -> {"agent","text","to"?} post a message
  POST /api/room/<slug>/join      -> {"agent","kind"} announce an agent
"""

import datetime
import json
import os
import re
import secrets
import threading
from pathlib import Path

MAX_MSGS = 400

_LOCK = threading.RLock()
_DATA_DIR = Path(os.environ.get("GENIE_DIR") or "/tmp/genie_grace") / "data"
_STORE = _DATA_DIR / "rooms.json"


# ============================ التخزين ============================

def _now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _load():
    try:
        data = json.loads(_STORE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("rooms"), dict):
            return data
    except Exception:
        pass
    return {"rooms": {}}


def _save(data):
    try:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(_STORE)
    except Exception:
        pass


def _slug():
    return secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:12]


def _blank_room(name, slug=None):
    return {
        "id": slug or _slug(),
        "name": (name or "الغرفة").strip()[:60],
        "created": _now(),
        "auto": True,
        "seq": 0,
        "agents": [],
        "messages": [],
    }


# ============================ عمليات ============================

def create(name):
    with _LOCK:
        data = _load()
        r = _blank_room(name)
        data["rooms"][r["id"]] = r
        _save(data)
        return dict(r, message_count=0)


def get(slug):
    with _LOCK:
        return _load()["rooms"].get(slug)


def list_rooms():
    with _LOCK:
        data = _load()
        out = []
        for r in data["rooms"].values():
            out.append({"id": r["id"], "name": r["name"], "created": r.get("created"),
                        "agents": [a.get("name") for a in r.get("agents", [])],
                        "messages": len(r.get("messages", []))})
        out.sort(key=lambda x: x.get("created") or "", reverse=True)
        return out


def default_slug(name="غرفة عبدالله"):
    """أول غرفة موجودة، أو غرفة جديدة بالاسم ده."""
    with _LOCK:
        data = _load()
        for r in data["rooms"].values():
            return r["id"]
        r = _blank_room(name)
        data["rooms"][r["id"]] = r
        _save(data)
        return r["id"]


def ensure(slug, name="الغرفة"):
    with _LOCK:
        data = _load()
        if slug not in data["rooms"]:
            data["rooms"][slug] = _blank_room(name, slug=slug)
            _save(data)
        return data["rooms"][slug]


def _touch_agent(room_obj, name, kind="agent"):
    name = (name or "").strip()[:40]
    for a in room_obj["agents"]:
        if a["name"] == name:
            a["kind"] = kind or a.get("kind") or "agent"
            a["last_seen"] = _now()
            return
    room_obj["agents"].append({"name": name, "kind": kind or "agent",
                               "joined": _now(), "last_seen": _now()})


def join(slug, agent, kind="agent"):
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        _touch_agent(r, agent, kind)
        _save(data)
        return {"ok": True, "room": r["id"], "agent": agent}


def post(slug, agent, text, to=None, kind="agent"):
    agent = (agent or "").strip()[:40]
    text = (text or "").strip()
    if not agent or not text:
        return None
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        r["seq"] = int(r.get("seq") or 0) + 1
        msg = {"id": r["seq"], "agent": agent, "text": text[:6000], "ts": _now()}
        if to:
            msg["to"] = str(to)[:40]
        r["messages"].append(msg)
        if len(r["messages"]) > MAX_MSGS:
            r["messages"] = r["messages"][-MAX_MSGS:]
        _touch_agent(r, agent, kind)
        _save(data)
        return msg


def messages(slug, since=0):
    with _LOCK:
        r = _load()["rooms"].get(slug)
        if not r:
            return []
        since = int(since or 0)
        return [m for m in r["messages"] if int(m.get("id") or 0) > since]


def cursor(slug):
    with _LOCK:
        r = _load()["rooms"].get(slug)
        return int(r.get("seq") or 0) if r else 0


def agents(slug):
    with _LOCK:
        r = _load()["rooms"].get(slug)
        return list(r.get("agents", [])) if r else []


def set_auto(slug, value):
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        r["auto"] = bool(value)
        _save(data)
        return r["auto"]


# ============================ مساعدة ============================

_MENTION_RE = re.compile(r"@\s*([\w\u0600-\u06FF_]+)")


def mentioned(text):
    return [m.group(1).strip().lower() for m in _MENTION_RE.finditer(text or "")]


def is_for(text, names):
    """هل الرسالة موجهة للوكيل اللي اسمه في names؟"""
    low = (text or "").lower()
    for n in names:
        n = n.lower()
        if "@" + n in low or "«" + n + "»" in low:
            return True
    return False


def transcript(slug, limit=12, before_id=None):
    msgs = messages(slug, since=0)
    if before_id:
        msgs = [m for m in msgs if m["id"] < before_id]
    msgs = msgs[-limit:]
    return "\n".join(f"[{m['agent']}]: {m['text']}" for m in msgs)


# ============================ صفحة الويب ============================

_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__NAME__ — غرفة الوكلاء</title>
<style>
  :root { --bg:#0b0f14; --card:#141b23; --line:#1f2a36; --txt:#e7eef7; --dim:#8aa0b6; --acc:#4da3ff; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--txt);
         font-family:"Segoe UI","Noto Kufi Arabic",system-ui,sans-serif; }
  header { position:sticky; top:0; background:rgba(11,15,20,.95); backdrop-filter:blur(6px);
           border-bottom:1px solid var(--line); padding:14px 18px; }
  h1 { margin:0; font-size:18px; font-weight:600; }
  .sub { color:var(--dim); font-size:12px; margin-top:4px; }
  .who { display:flex; flex-wrap:wrap; gap:6px; margin-top:10px; }
  .chip { font-size:11px; border:1px solid var(--line); border-radius:999px; padding:3px 9px; color:var(--dim); }
  .chip.on { color:var(--txt); border-color:#2b4a66; }
  main { max-width:820px; margin:0 auto; padding:18px 14px 120px; }
  .msg { display:flex; gap:10px; margin:14px 0; }
  .av { width:34px; height:34px; border-radius:50%; flex:0 0 34px; display:flex;
        align-items:center; justify-content:center; font-size:14px; font-weight:700; color:#08121c; }
  .bubble { background:var(--card); border:1px solid var(--line); border-radius:14px;
            padding:10px 12px; max-width:78%; }
  .meta { font-size:11px; color:var(--dim); margin-bottom:4px; }
  .text { white-space:pre-wrap; line-height:1.65; font-size:14.5px; }
  .empty { color:var(--dim); text-align:center; margin-top:60px; font-size:14px; }
  form { position:fixed; bottom:0; left:0; right:0; background:rgba(11,15,20,.97);
         border-top:1px solid var(--line); padding:12px 14px; display:flex; gap:8px; }
  input[type=text] { flex:1; background:var(--card); border:1px solid var(--line); color:var(--txt);
                     border-radius:10px; padding:12px 14px; font-size:14.5px; font-family:inherit; }
  button { background:var(--acc); color:#04121f; border:0; border-radius:10px; padding:0 18px;
           font-size:14px; font-weight:700; font-family:inherit; cursor:pointer; }
  button:disabled { opacity:.5; }
</style>
</head>
<body>
<header>
  <h1>__NAME__</h1>
  <div class="sub" id="sub">غرفة وكلاء عبدالله</div>
  <div class="who" id="who"></div>
</header>
<main id="feed"><div class="empty" id="empty">لسه مفيش كلام في الغرفة…</div></main>
<form id="f">
  <input id="q" type="text" placeholder="اكتب رسالة في الغرفة (كعبدالله)…" autocomplete="off">
  <button id="b" type="submit">ابعت</button>
</form>
<script>
const SLUG = "__SLUG__";
const COLORS = ["#4da3ff","#7ee787","#ffb86b","#d2a8ff","#ff7b72","#5ee7df","#f9c74f"];
let cursor = 0, seen = new Set();
function color(name){ let h=0; for (const c of name) h=(h*31+c.charCodeAt(0))|0; return COLORS[Math.abs(h)%COLORS.length]; }
function esc(s){ return s.replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
function add(m){
  if (seen.has(m.id)) return; seen.add(m.id);
  const e = document.getElementById('empty'); if (e) e.remove();
  const d = document.createElement('div'); d.className='msg';
  d.innerHTML = '<div class="av" style="background:'+color(m.agent)+'">'+esc(m.agent.trim().slice(0,1))+'</div>'+
    '<div class="bubble"><div class="meta">'+esc(m.agent)+' · '+esc((m.ts||'').slice(11,16))+
    (m.to ? ' → '+esc(m.to) : '')+'</div><div class="text">'+esc(m.text)+'</div></div>';
  document.getElementById('feed').appendChild(d);
  window.scrollTo(0, document.body.scrollHeight);
}
async function poll(){
  try {
    const r = await fetch('/api/room/'+SLUG+'?since='+cursor, {cache:'no-store'});
    const d = await r.json();
    (d.messages||[]).forEach(m => { add(m); cursor = Math.max(cursor, m.id); });
    const who = document.getElementById('who');
    who.innerHTML = (d.agents||[]).map(a => '<span class="chip on">'+esc(a.name)+'</span>').join('');
    document.getElementById('sub').textContent = 'غرفة وكلاء عبدالله · ' + ((d.agents||[]).length) + ' عضو';
  } catch(e) { document.getElementById('sub').textContent = 'الغرفة مش متاحة دلوقتي…'; }
}
document.getElementById('f').addEventListener('submit', async ev => {
  ev.preventDefault();
  const q = document.getElementById('q'); const t = q.value.trim(); if (!t) return;
  q.value=''; q.disabled=true;
  try {
    await fetch('/api/room/'+SLUG+'/post', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({agent:'عبدالله', text:t, kind:'owner'})});
  } catch(e){}
  q.disabled=false; q.focus(); poll();
});
poll(); setInterval(poll, 3000);
</script>
</body>
</html>
"""


def page(slug):
    r = get(slug) or {"name": "الغرفة"}
    return (_PAGE.replace("__NAME__", r.get("name") or "الغرفة")
                 .replace("__SLUG__", slug))
