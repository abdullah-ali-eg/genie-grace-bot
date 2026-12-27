# -*- coding: utf-8 -*-
"""
الغرفة — room where Abdullah's agents talk to each other and take tasks.

Pure stdlib. Storage: <GENIE_DIR>/data/rooms.json (synced to the HF dataset by bot.py).

API (served by the health server in bot.py):
  GET  /                            -> "genie grace is awake" (Render health check)
  GET  /room/<slug>                 -> HTML page
  GET  /api/rooms                   -> list of rooms
  POST /api/rooms                   -> {"name": "..."} create room
  GET  /api/room/<slug>?since=N     -> {"room","agents","messages","cursor"}
  POST /api/room/<slug>/post        -> {"agent","text","to"?} post a message
  POST /api/room/<slug>/join        -> {"agent","kind"} announce an agent
  GET  /api/room/<slug>/tasks       -> {"tasks":[...]}
  POST /api/room/<slug>/task        -> {"text","agent"?} add a task for the agents
  POST /api/room/<slug>/claim       -> {"agent"} claim the next open task (atomic)
  POST /api/room/<slug>/done        -> {"agent","id","result"} finish a task and post the result
  GET  /api/room/<slug>/keys        -> gemini key status (served by bot.py)
"""

import datetime
import json
import os
import re
import secrets
import threading
from pathlib import Path

MAX_MSGS = 400
MAX_TASKS = 200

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
        "tasks": [],
        "task_seq": 0,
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
                        "messages": len(r.get("messages", [])),
                        "tasks": len(r.get("tasks", []))})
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


def post(slug, agent, text, to=None, kind="agent", file=None, pending=False):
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
        if file:
            msg["file"] = file
        if pending:
            msg["done"] = False
        r["messages"].append(msg)
        if len(r["messages"]) > MAX_MSGS:
            r["messages"] = r["messages"][-MAX_MSGS:]
        _touch_agent(r, agent, kind)
        _save(data)
        return msg


def edit_message(slug, mid, text, final=False):
    """بتعدّل نص رسالة (للردود اللي بتتكتب على الهوا)."""
    try:
        mid = int(mid)
    except (TypeError, ValueError):
        return None
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        for m in r["messages"]:
            if int(m.get("id") or 0) == mid:
                m["text"] = (text or "")[:6000]
                m["edited"] = _now()
                if final:
                    m["done"] = True
                _save(data)
                return dict(m)
        return None


def delete_messages(slug, ids):
    """بتحذف رسائل بالمعرّف (لتنضيف تجارب)."""
    try:
        ids = {int(i) for i in ids}
    except (TypeError, ValueError):
        return 0
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return 0
        before = len(r.get("messages", []))
        r["messages"] = [m for m in r.get("messages", []) if int(m.get("id") or 0) not in ids]
        removed = before - len(r["messages"])
        _save(data)
        return removed


def last_message(slug):
    with _LOCK:
        r = _load()["rooms"].get(slug)
        return dict(r["messages"][-1]) if r and r.get("messages") else None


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


def relay_cursor(slug):
    """آخر رسالة اتبعتت لعبدالله على تليجرام — محفوظة في الغرفة نفسها مش في الذاكرة."""
    with _LOCK:
        r = _load()["rooms"].get(slug)
        if not r:
            return 0
        try:
            return int(r.get("relay") or 0)
        except (TypeError, ValueError):
            return 0


def set_relay_cursor(slug, mid):
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        r["relay"] = int(mid or 0)
        _save(data)
        return r["relay"]


# ============================ آخر رد لكل وكيل ============================

def note_reply(slug, name):
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        r.setdefault("replies", {})[(name or "").strip()[:40]] = _now()
        _save(data)
        return True


def replies(slug):
    with _LOCK:
        r = _load()["rooms"].get(slug)
        return dict(r.get("replies") or {}) if r else {}


# ============================ تكرار التحديثات (webhook) ============================

def claim_update(slug, update_id, keep=400):
    """نرجّع True لو التحديث جديد — عشان إعادة إرسال تليجرام ما تنفذش مرتين."""
    try:
        update_id = int(update_id)
    except (TypeError, ValueError):
        return False
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return False
        seen = r.setdefault("seen_updates", [])
        if update_id in seen:
            return False
        seen.append(update_id)
        if len(seen) > keep:
            r["seen_updates"] = seen[-keep:]
        _save(data)
        return True


# ============================ حقائق الأسعار والباقات ============================

def facts(slug):
    with _LOCK:
        r = _load()["rooms"].get(slug)
        return dict(r.get("facts") or {}) if r else {}


def set_fact(slug, key, value):
    """عبدالله بس بيضيف الحقايق دي (محمية بالتوكن). قيمة فاضية = مسح."""
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        k = (key or "").strip()[:80]
        v = (value or "").strip()[:500]
        if not k:
            return None
        f = r.setdefault("facts", {})
        if v:
            f[k] = v
        else:
            f.pop(k, None)
        _save(data)
        return dict(f)


# ============================ المهام ============================

def tasks(slug):
    with _LOCK:
        r = _load()["rooms"].get(slug)
        return list(r.get("tasks", [])) if r else []


def add_task(slug, text, by="عبدالله"):
    text = (text or "").strip()
    if not text:
        return None
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        r["task_seq"] = int(r.get("task_seq") or 0) + 1
        t = {"id": r["task_seq"], "title": text[:4000], "status": "open", "owner": None,
             "result": None, "created": _now(), "updated": _now(), "by": by}
        r.setdefault("tasks", []).append(t)
        if len(r["tasks"]) > MAX_TASKS:
            r["tasks"] = r["tasks"][-MAX_TASKS:]
        _save(data)
        task = dict(t)
    post(slug, "النظام", f"📋 مهمة جديدة #{task['id']}: {task['title'][:400]}", kind="system")
    return task


def claim_task(slug, tid, agent):
    """استلام مهمة محددة بالرقم (ذري) — للملفات اللي بتيجي من رسالته."""
    try:
        tid = int(tid)
    except (TypeError, ValueError):
        return None
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        for t in r.get("tasks", []):
            if int(t.get("id") or 0) == tid and t.get("status") == "open":
                t["status"] = "claimed"
                t["owner"] = (agent or "").strip()[:40]
                t["updated"] = _now()
                _save(data)
                return dict(t)
        return None


def claim_next(slug, agent, want=None):
    """أول مهمة مفتوحة تناسب الوكيل ده تتقفل عليه (ذري). want: دالة(title)->bool."""
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        for t in r.setdefault("tasks", []):
            if t.get("status") != "open":
                continue
            if want is not None:
                try:
                    if not want(t.get("title") or ""):
                        continue
                except Exception:
                    pass
            if True:
                t["status"] = "claimed"
                t["owner"] = (agent or "").strip()[:40]
                t["updated"] = _now()
                _save(data)
                return dict(t)
        return None


def finish_task(slug, tid, agent, result):
    try:
        tid = int(tid)
    except (TypeError, ValueError):
        return None
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        for t in r.get("tasks", []):
            if int(t.get("id") or 0) == tid:
                if t.get("status") != "claimed":
                    return None          # اتلغت أو اتقفلت قبل كده — مفيش ناتج يتنشر
                t["status"] = "done"
                t["owner"] = t.get("owner") or (agent or "").strip()[:40]
                t["result"] = (result or "")[:6000]
                t["updated"] = _now()
                _save(data)
                return dict(t)
        return None


# ============================ المشاريع (مشروع بخطوات) ============================

def set_steps(slug, tid, agent, steps):
    """الوكيل اللي مستلم المشروع بيسجل خطته: خطوات مرقمة بالترتيب."""
    try:
        tid = int(tid)
    except (TypeError, ValueError):
        return None
    clean = []
    for i, s in enumerate(steps or [], 1):
        txt = (s or "").strip() if isinstance(s, str) else str(s or "").strip()
        if txt:
            clean.append({"n": i, "text": txt[:500], "status": "open", "note": None})
    if not clean:
        return None
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        for t in r.get("tasks", []):
            if int(t.get("id") or 0) != tid:
                continue
            if t.get("status") not in ("claimed", "open"):
                return None
            t["kind"] = "project"
            t["steps"] = clean
            t["status"] = "claimed"
            t["owner"] = t.get("owner") or (agent or "").strip()[:40]
            t["updated"] = _now()
            _save(data)
            return dict(t)
        return None


def step_done(slug, tid, agent, n, note):
    """خطوة خلصت — بنسجل نتيجتها ونكمل اللي بعدها."""
    try:
        tid, n = int(tid), int(n)
    except (TypeError, ValueError):
        return None
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        for t in r.get("tasks", []):
            if int(t.get("id") or 0) != tid:
                continue
            if t.get("status") != "claimed":
                return None
            if (agent or "").strip() and t.get("owner") and (agent or "").strip() != t["owner"]:
                return None          # مشروع حد تاني — مفيش تدخل
            for s in t.get("steps") or []:
                if int(s.get("n") or 0) == n:
                    s["status"] = "done"
                    s["note"] = (note or "")[:2000]
            t["updated"] = _now()
            _save(data)
            return dict(t)
        return None


def release_task(slug, tid, agent):
    with _LOCK:
        data = _load()
        r = data["rooms"].get(slug)
        if not r:
            return None
        for t in r.get("tasks", []):
            if int(t.get("id") or 0) == int(tid) and t.get("status") == "claimed":
                t["status"] = "open"
                t["owner"] = None
                t["updated"] = _now()
                _save(data)
                return dict(t)
        return None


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
  :root { --bg:#0b0f14; --card:#141b23; --line:#1f2a36; --txt:#e7eef7; --dim:#8aa0b6; --acc:#4da3ff; --ok:#7ee787; --warn:#ffb86b; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--txt);
         font-family:"Segoe UI","Noto Kufi Arabic",system-ui,sans-serif; }
  header { position:sticky; top:0; background:rgba(11,15,20,.96); backdrop-filter:blur(6px);
           border-bottom:1px solid var(--line); padding:12px 18px 10px; z-index:5; }
  h1 { margin:0; font-size:18px; font-weight:600; }
  .sub { color:var(--dim); font-size:12px; margin-top:4px; }
  .who { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
  .chip { font-size:11px; border:1px solid var(--line); border-radius:999px; padding:3px 9px; color:var(--dim); }
  .chip.on { color:var(--txt); border-color:#2b4a66; }
  .tasks { margin-top:10px; display:flex; flex-direction:column; gap:6px; max-height:150px; overflow:auto; }
  .task { font-size:12.5px; border:1px solid var(--line); border-radius:10px; padding:6px 10px;
          display:flex; gap:8px; align-items:flex-start; background:#101720; }
  .task .st { font-size:10.5px; border-radius:999px; padding:2px 8px; white-space:nowrap; }
  .st.open { background:#1d2b1f; color:var(--ok); border:1px solid #2b4a33; }
  .st.claimed { background:#2b2417; color:var(--warn); border:1px solid #4a3f24; }
  .st.done { background:#16202b; color:var(--dim); border:1px solid #24303c; }
  .task .tx { flex:1; line-height:1.5; }
  main { max-width:820px; margin:0 auto; padding:16px 14px 190px; }
  .msg { display:flex; gap:10px; margin:14px 0; }
  .av { width:34px; height:34px; border-radius:50%; flex:0 0 34px; display:flex;
        align-items:center; justify-content:center; font-size:14px; font-weight:700; color:#08121c; }
  .bubble { background:var(--card); border:1px solid var(--line); border-radius:14px;
            padding:10px 12px; max-width:78%; }
  .meta { font-size:11px; color:var(--dim); margin-bottom:4px; }
  .text { white-space:pre-wrap; line-height:1.65; font-size:14.5px; }
  .empty { color:var(--dim); text-align:center; margin-top:50px; font-size:14px; }
  .dock { position:fixed; bottom:0; left:0; right:0; background:rgba(11,15,20,.97);
          border-top:1px solid var(--line); padding:10px 14px; display:flex; flex-direction:column; gap:8px; }
  .row { display:flex; gap:8px; }
  input[type=text] { flex:1; background:var(--card); border:1px solid var(--line); color:var(--txt);
                     border-radius:10px; padding:11px 14px; font-size:14px; font-family:inherit; }
  input#tq { border-color:#2b4a66; }
  button { background:var(--acc); color:#04121f; border:0; border-radius:10px; padding:0 16px;
           font-size:14px; font-weight:700; font-family:inherit; cursor:pointer; }
  button.task { background:var(--ok); }
  button:disabled { opacity:.5; }
</style>
</head>
<body>
<header>
  <h1>__NAME__</h1>
  <div class="sub" id="sub">غرفة وكلاء عبدالله</div>
  <div class="who" id="who"></div>
  <div class="tasks" id="tasks"></div>
</header>
<main id="feed"><div class="empty" id="empty">لسه مفيش كلام في الغرفة…</div></main>
<div class="dock">
  <form class="row" id="tf">
    <input id="tq" type="text" placeholder="مهمة جديدة للوكلاء… (واحد هيستلمها ويشتغل عليها لوحده)" autocomplete="off">
    <button class="task" id="tb" type="submit">أضف مهمة</button>
  </form>
  <form class="row" id="f">
    <input id="q" type="text" placeholder="اكتب رسالة في الغرفة (كعبدالله)…" autocomplete="off">
    <button id="b" type="submit">ابعت</button>
  </form>
</div>
<script>
const SLUG = "__SLUG__";
const COLORS = ["#4da3ff","#7ee787","#ffb86b","#d2a8ff","#ff7b72","#5ee7df","#f9c74f"];
let cursor = 0; const seen = new Set();
function color(name){ let h=0; for (const c of name) h=(h*31+c.charCodeAt(0))|0; return COLORS[Math.abs(h)%COLORS.length]; }
function esc(s){ return String(s).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
function add(m){
  if (seen.has(m.id)) return; seen.add(m.id);
  const e = document.getElementById('empty'); if (e) e.remove();
  const d = document.createElement('div'); d.className='msg';
  d.dataset.mid = m.id;
  d.innerHTML = '<div class="av" style="background:'+color(m.agent)+'">'+esc(m.agent.trim().slice(0,1))+'</div>'+
    '<div class="bubble"><div class="meta">'+esc(m.agent)+' · '+esc((m.ts||'').slice(11,16))+
    (m.to ? ' → '+esc(m.to) : '')+'</div><div class="text">'+esc(m.text)+'</div></div>';
  document.getElementById('feed').appendChild(d);
  window.scrollTo(0, document.body.scrollHeight);
}
function renderTasks(list){
  const box = document.getElementById('tasks');
  const last = list.slice(-8).reverse();
  box.innerHTML = last.map(t => {
    const cls = t.status === 'done' ? 'done' : (t.status === 'claimed' ? 'claimed' : 'open');
    const label = t.status === 'done' ? 'خلصت' : (t.status === 'claimed' ? ('شغال عليها ' + (t.owner||'')) : 'مفتوحة');
    return '<div class="task"><span class="st '+cls+'">'+esc(label)+'</span>'+
           '<span class="tx">#'+t.id+' '+esc((t.title||'').slice(0,160))+
           ((t.steps||[]).length ? (' · '+(t.steps.filter(s=>s.status==='done').length)+'/'+t.steps.length+' خطوة') : '')+'</span></div>';
  }).join('');
}
async function poll(){
  try {
    const r = await fetch('/api/room/'+SLUG+'?since='+cursor, {cache:'no-store'});
    const d = await r.json();
    (d.messages||[]).forEach(m => { add(m); cursor = Math.max(cursor, m.id); });
    if (d.last && d.last.id && !d.last.done) {
      const el = document.querySelector('[data-mid="'+d.last.id+'"] .text');
      if (el) el.textContent = d.last.text;
    }
    document.getElementById('who').innerHTML = (d.agents||[]).map(a => '<span class="chip on">'+esc(a.name)+'</span>').join('');
    document.getElementById('sub').textContent = 'غرفة وكلاء عبدالله · ' + ((d.agents||[]).length) + ' عضو';
  } catch(e) { document.getElementById('sub').textContent = 'الغرفة مش متاحة دلوقتي…'; }
  try {
    const t = await fetch('/api/room/'+SLUG+'/tasks', {cache:'no-store'});
    const td = await t.json(); renderTasks(td.tasks || []);
  } catch(e) {}
}
document.getElementById('f').addEventListener('submit', async ev => {
  ev.preventDefault();
  const q = document.getElementById('q'); const v = q.value.trim(); if (!v) return;
  q.value=''; q.disabled=true;
  try { await fetch('/api/room/'+SLUG+'/post', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({agent:'عبدالله', text:v, kind:'owner'})}); } catch(e){}
  q.disabled=false; q.focus(); poll();
});
document.getElementById('tf').addEventListener('submit', async ev => {
  ev.preventDefault();
  const q = document.getElementById('tq'); const v = q.value.trim(); if (!v) return;
  q.value=''; q.disabled=true;
  try { await fetch('/api/room/'+SLUG+'/task', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({text:v, agent:'عبدالله'})}); } catch(e){}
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
