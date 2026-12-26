# -*- coding: utf-8 -*-
"""
جني جرايس — مساعد شخصي على طريقة J.A.R.V.I.S
=============================================
كود واحد جاهز للتشغيل على Google Colab. مجاني بالكامل.

المحرك: gemini-2.5-flash عبر Google AI Studio
المفتاح المجاني: https://aistudio.google.com/apikey

الأدوات الحقيقية:
  1) create_excel        → ملف .xlsx حقيقي (openpyxl)
  2) create_word         → ملف .docx حقيقي (python-docx)
  3) add_task / list_tasks / complete_task → مهام يومية في ملف JSON
  4) save_campaign_plan  → خطة حملة إعلانية/سوشيال كـ JSON
  5) save_video_script   → سكربت فيديو كامل كـ JSON
  6) list_outputs        → كل الملفات اللي اتعملت

بوابة الموافقة (حقيقية مش نص):
  publish_social_post / launch_paid_campaign / spend_money
  مش بتنفذ ولا بتسجل حاجة غير لما عبدالله نفسه يكتب في الشات:
      موافق <الكود>
  الكود بيتولّد في لحظة المحاولة، وصالح مرة واحدة، والجلسة دي بس.
  الموديل نفسه مش قادر يمنح موافقة: المنح بيحصل من سطر إدخال المستخدم فقط.

التشغيل: الصق الملف كله في خلية Colab واضغط Run، أو نزّله وارفع/شغّل.
"""

import json
import os
import re
import sys
import subprocess
import secrets
import datetime
from pathlib import Path

# ============================ الإعدادات ============================

MODEL_NAME = "gemini-2.5-flash"

# سيب ده فاضي واستخدم Colab Secrets باسم GEMINI_API_KEY (أأمن).
# أو الصق المفتاح هنا بين العلامتين لو مش عارف تستخدم Secrets.
PASTE_KEY_HERE = ""


def _ensure_packages():
    """بتثبت المكتبات الناقصة لوحدها (Colab بيبدأ نضيف)."""
    need = []
    for module_name, pip_name in (("openpyxl", "openpyxl"),
                                  ("docx", "python-docx"),
                                  ("google.genai", "google-genai")):
        try:
            __import__(module_name)
        except ImportError:
            need.append(pip_name)
    if need:
        print("⏳ بتثبت المكتبات الناقصة: " + ", ".join(need))
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *need])
        print("✅ المكتبات جاهزة")


def _base_dir():
    import os as _os
    env = (_os.environ.get("GENIE_DIR") or "").strip()
    if env:
        return Path(env)
    try:
        import google.colab  # noqa: F401
        return Path("/content/genie_grace")
    except ImportError:
        return Path.cwd() / "genie_grace"


BASE_DIR = _base_dir()
OUT_DIR = BASE_DIR / "output"
DATA_DIR = BASE_DIR / "data"
for _d in (OUT_DIR, DATA_DIR,
           OUT_DIR / "excel", OUT_DIR / "word",
           OUT_DIR / "campaigns", OUT_DIR / "scripts", OUT_DIR / "publish_queue"):
    _d.mkdir(parents=True, exist_ok=True)

TASKS_FILE = DATA_DIR / "tasks.json"
EXPENSES_FILE = DATA_DIR / "expenses.jsonl"
LOG_FILE = DATA_DIR / "actions_log.jsonl"


# ============================ أدوات مساعدة ============================

def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _stamp():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def _safe_name(name, default="ملف"):
    """تنضيف اسم الملف من أي حاجة تخرجه بره مجلد المخرجات."""
    name = (name or "").strip()
    name = name.replace("/", "-").replace("\\", "-").replace("..", "-")
    name = re.sub(r'[\x00-\x1f:*?"<>|]', "", name)
    name = name.strip(" .")
    return name[:80] or default


def _log(action, detail, status="ok"):
    rec = {"ts": _now(), "action": action, "status": status, "detail": detail}
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _ok(message, **extra):
    out = {"status": "ok", "message": message}
    out.update(extra)
    return out


def _err(message, **extra):
    out = {"status": "error", "message": message}
    out.update(extra)
    return out


def _show(result):
    """طباعة نتيجة أداة بشكل مقروء في وضع التجربة."""
    if not isinstance(result, dict):
        print(result)
        return
    print(("✅ " if result.get("status") == "ok" else "⛔ ") + str(result.get("message", result)))
    if result.get("path"):
        print("   📄 " + str(result["path"]))
    if result.get("approval_code"):
        print("   🔐 كود الموافقة: " + result["approval_code"])


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ==================== بوابة الموافقة الحقيقية ====================

APPROVALS = {}  # code -> dict
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

APPROVAL_RE = re.compile(
    r"(?:موافق(?:ة)?|أوافق|اوافق|approve|approved)\s*[:#\-–]?\s*([A-Za-z0-9]{6})",
    re.IGNORECASE,
)


def _new_code():
    while True:
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        if code not in APPROVALS:
            return code


def _gate(action, summary, approval_id=""):
    """
    بترجع None لو العملية مسموحة (بموافقة حقيقية اتاخدت من المستخدم).
    غير كده بترجع dict فيه كود موافقة جديد ورسالة للمستخدم.
    """
    approval_id = (approval_id or "").strip().upper()
    rec = APPROVALS.get(approval_id)
    if rec and rec["action"] == action and rec["granted"] and not rec["used"]:
        rec["used"] = True
        rec["used_at"] = _now()
        _log(action, summary, status="approved_and_executed")
        return None

    # لو نفس الطلب لسه مستني موافقة، نرجّع نفس الكود بدل ما نولّد أكواد كتير
    code = None
    for existing, rec2 in APPROVALS.items():
        if (not rec2["granted"] and not rec2["used"]
                and rec2["action"] == action and rec2["summary"] == summary):
            code = existing
            break
    if code is None:
        code = _new_code()
        APPROVALS[code] = {
            "action": action,
            "summary": summary,
            "created_at": _now(),
            "granted": False,
            "used": False,
        }
        _log(action, summary, status="approval_required")
    return {
        "status": "approval_required",
        "approval_code": code,
        "action": action,
        "summary": summary,
        "message": (
            "⛔ محتاج موافقة صريحة من عبدالله قبل التنفيذ. مفيش حاجة اتعملت. "
            f"اعرض عليه الملخص ده بالحرف: «{summary}» وقول له يكتب: موافق {code} "
            "— الكود صالح مرة واحدة، في الجلسة دي بس، ومش أنت اللي بتمنحه."
        ),
    }


def grant_approval(code, source):
    """المنح من سطر المستخدم فقط. ممنوع تتنادى من الموديل."""
    if source != "user_input":
        raise RuntimeError("الموافقة بتتاخد من إدخال المستخدم بس")
    code = (code or "").strip().upper()
    rec = APPROVALS.get(code)
    if not rec:
        return False, "الكود مش موجود"
    if rec["used"]:
        return False, "الكود ده اتستخدم خلاص"
    rec["granted"] = True
    rec["granted_at"] = _now()
    _log("approval_granted", rec["summary"])
    return True, rec["summary"]


def grant_from_user_text(text):
    """بتتنادى على كل رسالة بيكتبها عبدالله. بترجع None لو مفيش كود موافقة."""
    m = APPROVAL_RE.search(text or "")
    if not m:
        return None
    return grant_approval(m.group(1), source="user_input")


def pending_approvals():
    return [(c, r) for c, r in APPROVALS.items() if not r["used"] and not r["granted"]]


# ============================ أداة ١: Excel ============================

def create_excel(file_name: str, headers: list[str], rows: list[list[str]], sheet_name: str = "Sheet1") -> dict:
    """ينشئ ملف Excel حقيقي (.xlsx) ويحفظه في مجلد المخرجات ويرجع مساره.

    Args:
        file_name: اسم الملف بدون امتداد، مثل: ميزانية_حملة_رمضان.
        headers: عناوين الأعمدة بالترتيب.
        rows: الصفوف، كل صف قائمة قيم بنفس ترتيب العناوين.
        sheet_name: اسم ورقة العمل داخل الملف.

    Returns:
        dict فيه status و message و path (مسار الملف) و rows_count.
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils import get_column_letter

        if not headers:
            return _err("لازم عناوين أعمدة (headers) قبل إنشاء الشيت.")

        wb = Workbook()
        ws = wb.active
        ws.title = (_safe_name(sheet_name, "Sheet1")[:31] or "Sheet1")
        ws.sheet_view.rightToLeft = True

        thin = Side(style="thin", color="D0D0D0")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        head_fill = PatternFill("solid", fgColor="1F3864")
        head_font = Font(bold=True, color="FFFFFF", size=11)

        for col, title in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col, value=str(title))
            cell.fill = head_fill
            cell.font = head_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
        ws.row_dimensions[1].height = 26

        for r_i, row in enumerate(rows or [], start=2):
            for c_i, value in enumerate(list(row)[:len(headers)], start=1):
                text = "" if value is None else str(value)
                num = None
                try:
                    if text.strip() not in ("",) and re.fullmatch(r"-?\d+(\.\d+)?", text.strip().replace(",", "")):
                        num = float(text.strip().replace(",", ""))
                        if num.is_integer():
                            num = int(num)
                except (ValueError, AttributeError):
                    num = None
                cell = ws.cell(row=r_i, column=c_i, value=num if num is not None else text)
                cell.border = border
                cell.alignment = Alignment(horizontal="right", vertical="center", wrap_text=True)

        for col in range(1, len(headers) + 1):
            width = len(str(headers[col - 1])) + 4
            for row in (rows or []):
                if col - 1 < len(row):
                    width = max(width, min(len(str(row[col - 1])) + 3, 45))
            ws.column_dimensions[get_column_letter(col)].width = max(12, width)

        ws.freeze_panes = "A2"
        if rows:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"

        path = OUT_DIR / "excel" / f"{_safe_name(file_name, 'جدول')}.xlsx"
        wb.save(path)
        _log("create_excel", f"{path} ({len(rows or [])} صف)")
        return _ok(f"ملف Excel جاهز: {path.name}",
                   path=str(path), rows_count=len(rows or []),
                   columns=len(headers))
    except Exception as e:
        _log("create_excel", str(e), status="error")
        return _err(f"فشل إنشاء ملف Excel: {type(e).__name__}: {e}")


# ============================ أداة ٢: Word ============================

def _rtl(paragraph):
    """يخلي الفقرة عربية من اليمين للشمال."""
    try:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        pPr = paragraph._p.get_or_add_pPr()
        pPr.set("bidi", "1")
    except Exception:
        pass
    return paragraph


def create_word(file_name: str, title: str, sections: list[list[str]], subtitle: str = "") -> dict:
    """ينشئ مستند Word حقيقي (.docx) ويحفظه في مجلد المخرجات ويرجع مساره.

    Args:
        file_name: اسم الملف بدون امتداد، مثل: عرض_سعر_جريس.
        title: عنوان المستند الرئيسي.
        sections: أقسام المستند، كل عنصر قائمة من عنصرين: [عنوان القسم, نص القسم].
        subtitle: سطر تحت العنوان (اختياري).

    Returns:
        dict فيه status و message و path (مسار الملف) و sections_count.
    """
    try:
        from docx import Document
        from docx.shared import Pt, RGBColor

        doc = Document()
        try:
            doc.styles["Normal"].font.name = "Arial"
            doc.styles["Normal"].font.size = Pt(12)
        except Exception:
            pass

        head = doc.add_heading(level=0)
        run = head.add_run(title or "مستند")
        run.font.size = Pt(24)
        run.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
        _rtl(head)

        if subtitle:
            p = doc.add_paragraph()
            r = p.add_run(subtitle)
            r.italic = True
            r.font.size = Pt(12)
            r.font.color.rgb = RGBColor(0x60, 0x60, 0x60)
            _rtl(p)

        count = 0
        for item in (sections or []):
            if isinstance(item, str):
                item = [item, ""]
            if not isinstance(item, (list, tuple)) or not item:
                continue
            heading = str(item[0]) if len(item) > 0 else ""
            body = str(item[1]) if len(item) > 1 else ""
            if heading:
                h = doc.add_heading(level=1)
                hr = h.add_run(heading)
                hr.font.size = Pt(15)
                hr.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
                _rtl(h)
            if body:
                for chunk in body.split("\n"):
                    if chunk.strip():
                        _rtl(doc.add_paragraph(chunk.strip()))
            count += 1

        path = OUT_DIR / "word" / f"{_safe_name(file_name, 'مستند')}.docx"
        doc.save(path)
        _log("create_word", f"{path} ({count} قسم)")
        return _ok(f"ملف Word جاهز: {path.name}", path=str(path), sections_count=count)
    except Exception as e:
        _log("create_word", str(e), status="error")
        return _err(f"فشل إنشاء ملف Word: {type(e).__name__}: {e}")


# ==================== أدوات ٣: المهام اليومية ====================

def _load_tasks():
    data = _read_json(TASKS_FILE, {"next_id": 1, "tasks": []})
    if not isinstance(data, dict):
        data = {"next_id": 1, "tasks": []}
    data.setdefault("next_id", 1)
    data.setdefault("tasks", [])
    return data


def add_task(title: str, due_date: str = "", priority: str = "عادي", notes: str = "") -> dict:
    """يضيف مهمة يومية جديدة ويحفظها في ملف JSON دائم.

    Args:
        title: عنوان المهمة.
        due_date: تاريخ الاستحقاق بصيغة YYYY-MM-DD (اختياري).
        priority: عالي أو عادي أو منخفض.
        notes: ملاحظات إضافية (اختياري).

    Returns:
        dict فيه status و message و task_id و tasks_count.
    """
    try:
        title = (title or "").strip()
        if not title:
            return _err("المهمة محتاجة عنوان.")
        data = _load_tasks()
        task = {
            "id": data["next_id"],
            "title": title,
            "due_date": (due_date or "").strip(),
            "priority": (priority or "عادي").strip(),
            "notes": (notes or "").strip(),
            "status": "open",
            "created_at": _now(),
            "done_at": "",
        }
        data["tasks"].append(task)
        data["next_id"] += 1
        _write_json(TASKS_FILE, data)
        _log("add_task", f"#{task['id']} {title}")
        open_count = sum(1 for t in data["tasks"] if t["status"] == "open")
        return _ok(f"اتضافت المهمة #{task['id']}: {title}",
                   task_id=task["id"], tasks_count=len(data["tasks"]), open_count=open_count)
    except Exception as e:
        _log("add_task", str(e), status="error")
        return _err(f"فشل حفظ المهمة: {type(e).__name__}: {e}")


def list_tasks(show_done: bool = False) -> dict:
    """يعرض المهام اليومية المحفوظة.

    Args:
        show_done: لو True يعرض المهام المكتملة كمان.

    Returns:
        dict فيه status و message و tasks (قائمة المهام) و open_count.
    """
    try:
        data = _load_tasks()
        tasks = [t for t in data["tasks"] if show_done or t["status"] == "open"]
        tasks.sort(key=lambda t: (t["status"] != "open", t.get("due_date") or "9999", t["id"]))
        if not tasks:
            return _ok("مفيش مهام مفتوحة دلوقتي.", tasks=[], open_count=0)
        lines = []
        for t in tasks:
            mark = "✔" if t["status"] == "done" else "•"
            due = f" — مستحقة {t['due_date']}" if t.get("due_date") else ""
            lines.append(f"{mark} #{t['id']} [{t.get('priority', 'عادي')}] {t['title']}{due}")
        open_count = sum(1 for t in data["tasks"] if t["status"] == "open")
        return _ok("المهام:\n" + "\n".join(lines), tasks=tasks, open_count=open_count)
    except Exception as e:
        return _err(f"فشل قراءة المهام: {type(e).__name__}: {e}")


def complete_task(task_id: int) -> dict:
    """يعلّم مهمة كمكتملة.

    Args:
        task_id: رقم المهمة اللي ظهر في قائمة المهام.

    Returns:
        dict فيه status و message.
    """
    try:
        data = _load_tasks()
        for t in data["tasks"]:
            if int(t["id"]) == int(task_id):
                if t["status"] == "done":
                    return _ok(f"المهمة #{task_id} مكتملة أصلاً.", task_id=int(task_id))
                t["status"] = "done"
                t["done_at"] = _now()
                _write_json(TASKS_FILE, data)
                _log("complete_task", f"#{task_id} {t['title']}")
                return _ok(f"اتقفلت المهمة #{task_id}: {t['title']}", task_id=int(task_id))
        return _err(f"مفيش مهمة بالرقم {task_id}.")
    except Exception as e:
        return _err(f"فشل إكمال المهمة: {type(e).__name__}: {e}")


# ==================== أداة ٤: خطة حملة ====================

def save_campaign_plan(name: str, goal: str, platform: str, budget_egp: float,
                       audience: str, offer: str = "",
                       content_ideas: list[str] = None,
                       schedule: list[str] = None,
                       kpis: list[str] = None) -> dict:
    """يحفظ خطة حملة إعلانية أو سوشيال كاملة في ملف JSON (تخطيط بس، مفيش صرف ولا نشر).

    Args:
        name: اسم الحملة.
        goal: هدف الحملة (مبيعات، رسائل، متابعين...).
        platform: المنصة (Instagram, Facebook, TikTok...).
        budget_egp: الميزانية المقترحة بالجنيه (0 يعني عضوي بدون فلوس).
        audience: الجمهور المستهدف.
        offer: العرض أو الرسالة الأساسية.
        content_ideas: أفكار المحتوى/المنشورات.
        schedule: جدول النشر، كل عنصر يوم أو تاريخ ووقت.
        kpis: مؤشرات النجاح.

    Returns:
        dict فيه status و message و path (مسار ملف الخطة).
    """
    try:
        if not (name or "").strip():
            return _err("الحملة محتاجة اسم.")
        plan = {
            "kind": "campaign_plan",
            "name": name.strip(),
            "goal": goal,
            "platform": platform,
            "budget_egp": float(budget_egp or 0),
            "audience": audience,
            "offer": offer,
            "content_ideas": content_ideas or [],
            "schedule": schedule or [],
            "kpis": kpis or [],
            "status": "draft",
            "needs_approval_before_launch": True,
            "created_at": _now(),
        }
        path = OUT_DIR / "campaigns" / f"{_safe_name(name, 'حملة')}-{_stamp()}.json"
        _write_json(path, plan)
        _log("save_campaign_plan", str(path))
        note = ""
        if plan["budget_egp"] > 0:
            note = " الخطة متحفوظة كمسودة؛ أي صرف فعلي بيحتاج موافقة صريحة منفصلة."
        return _ok(f"خطة الحملة اتحفظت: {path.name}.{note}", path=str(path),
                   budget_egp=plan["budget_egp"])
    except Exception as e:
        return _err(f"فشل حفظ خطة الحملة: {type(e).__name__}: {e}")


# ==================== أداة ٥: سكربت فيديو ====================

def save_video_script(title: str, duration_seconds: int, scenes: list[list[str]],
                      style: str = "", voiceover_language: str = "عربي مصري") -> dict:
    """يحفظ سكربت فيديو كامل (لقطات + تعليق صوتي + برومبت التوليد) في ملف JSON.

    Args:
        title: عنوان الفيديو.
        duration_seconds: المدة الكلية بالثواني.
        scenes: اللقطات، كل عنصر قائمة من أربعة: [المدة بالثواني, الوصف البصري, التعليق الصوتي, برومبت توليد الفيديو].
        style: ستايل الفيديو (سينمائي، ريلز سريع...).
        voiceover_language: لغة التعليق الصوتي.

    Returns:
        dict فيه status و message و path و scenes_count.
    """
    try:
        if not (title or "").strip():
            return _err("الفيديو محتاج عنوان.")
        clean = []
        for i, sc in enumerate(scenes or [], start=1):
            if isinstance(sc, str):
                sc = [sc]
            sc = list(sc) + [""] * (4 - len(sc))
            clean.append({
                "shot": i,
                "seconds": sc[0],
                "visual": sc[1],
                "voiceover": sc[2],
                "prompt": sc[3],
            })
        script = {
            "kind": "video_script",
            "title": title.strip(),
            "duration_seconds": int(duration_seconds or 0),
            "style": style,
            "voiceover_language": voiceover_language,
            "scenes": clean,
            "created_at": _now(),
        }
        path = OUT_DIR / "scripts" / f"{_safe_name(title, 'فيديو')}-{_stamp()}.json"
        _write_json(path, script)
        _log("save_video_script", str(path))
        return _ok(f"سكربت الفيديو اتحفظ: {path.name} — عدد اللقطات: {len(clean)}.",
                   path=str(path), scenes_count=len(clean))
    except Exception as e:
        return _err(f"فشل حفظ سكربت الفيديو: {type(e).__name__}: {e}")


# ============ الأدوات الحساسة (ورا بوابة الموافقة) ============

def publish_social_post(platform: str, text: str, scheduled_for: str = "", approval_id: str = "") -> dict:
    """ينشر منشور على السوشيال. محجوز بموافقة صريحة: بترجع approval_required مع كود لحد ما عبدالله يكتب «موافق الكود».

    Args:
        platform: المنصة (Instagram, Facebook, TikTok...).
        text: نص المنشور كامل.
        scheduled_for: وقت النشر المقترح (اختياري).
        approval_id: كود الموافقة اللي المستخدم كتبه (سيبه فاضي في أول محاولة).

    Returns:
        dict فيه status: approval_required أو ok، وكود الموافقة لو مطلوب.
    """
    summary = f"نشر منشور على {platform}" + (f" الساعة {scheduled_for}" if scheduled_for else "")
    summary += f" بالنص: «{(text or '')[:160]}»"
    refusal = _gate("publish_social_post", summary, approval_id)
    if refusal:
        return refusal
    try:
        item = {
            "platform": platform,
            "text": text,
            "scheduled_for": scheduled_for,
            "approved_at": _now(),
            "status": "queued_locally",
            "note": "اتسجل في الطابور بعد موافقة صريحة. النشر الفعلي على المنصة محتاج ربط حساب/API — الكود ده مش بينشر لوحده.",
        }
        path = OUT_DIR / "publish_queue" / f"{_safe_name(platform, 'post')}-{_stamp()}.json"
        _write_json(path, item)
        return _ok(f"المنشور دخل طابور النشر بعد الموافقة: {path.name}. "
                   "ملحوظة: اتسجل عندنا، والنشر الفعلي على المنصة لسه محتاج ربط الحساب.",
                   path=str(path))
    except Exception as e:
        return _err(f"فشل تسجيل المنشور: {type(e).__name__}: {e}")


def launch_paid_campaign(plan_name: str, budget_egp: float, approval_id: str = "") -> dict:
    """يفعّل حملة مدفوعة بميزانية. محجوز بموافقة صريحة على المبلغ بالظبط.

    Args:
        plan_name: اسم خطة الحملة المحفوظة.
        budget_egp: المبلغ المطلوب صرفه بالجنيه.
        approval_id: كود الموافقة اللي المستخدم كتبه (سيبه فاضي في أول محاولة).

    Returns:
        dict فيه status: approval_required أو ok.
    """
    try:
        amount = float(budget_egp or 0)
    except (TypeError, ValueError):
        return _err("الميزانية لازم تكون رقم.")
    if amount <= 0:
        return _err("الحملة المدفوعة محتاجة ميزانية أكبر من صفر.")
    summary = f"تفعيل حملة مدفوعة «{plan_name}» بميزانية {amount:,.0f} جنيه"
    refusal = _gate("launch_paid_campaign", summary, approval_id)
    if refusal:
        return refusal
    try:
        rec = {"plan_name": plan_name, "budget_egp": amount,
               "approved_at": _now(), "status": "approved_locally",
               "note": "اتسجلت الموافقة على الصرف. التنفيذ الفعلي على منصة الإعلانات محتاج ربط حساب الإعلانات."}
        path = OUT_DIR / "campaigns" / f"تفعيل-{_safe_name(plan_name, 'حملة')}-{_stamp()}.json"
        _write_json(path, rec)
        with open(EXPENSES_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": _now(), "purpose": f"حملة مدفوعة: {plan_name}",
                                "amount_egp": amount, "status": "approved"}, ensure_ascii=False) + "\n")
        return _ok(f"اتسجلت الموافقة على {amount:,.0f} جنيه لحملة «{plan_name}».", path=str(path))
    except Exception as e:
        return _err(f"فشل تسجيل تفعيل الحملة: {type(e).__name__}: {e}")


def spend_money(purpose: str, amount_egp: float, approval_id: str = "") -> dict:
    """يسجل مصروف بمبلغ محدد. محجوز بموافقة صريحة على المبلغ.

    Args:
        purpose: المصروف على إيه.
        amount_egp: المبلغ بالجنيه.
        approval_id: كود الموافقة اللي المستخدم كتبه (سيبه فاضي في أول محاولة).

    Returns:
        dict فيه status: approval_required أو ok.
    """
    try:
        amount = float(amount_egp or 0)
    except (TypeError, ValueError):
        return _err("المبلغ لازم يكون رقم.")
    if amount <= 0:
        return _err("المبلغ لازم يكون أكبر من صفر.")
    summary = f"صرف {amount:,.0f} جنيه على: {purpose}"
    refusal = _gate("spend_money", summary, approval_id)
    if refusal:
        return refusal
    try:
        with open(EXPENSES_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": _now(), "purpose": purpose, "amount_egp": amount,
                                "status": "approved"}, ensure_ascii=False) + "\n")
        return _ok(f"اتسجل المصروف: {amount:,.0f} جنيه على {purpose}.", amount_egp=amount)
    except Exception as e:
        return _err(f"فشل تسجيل المصروف: {type(e).__name__}: {e}")


# ==================== أداة ٦: عرض المخرجات ====================

def list_outputs() -> dict:
    """يعرض كل الملفات اللي جني جرايس عملها لحد دلوقتي مع مساراتها.

    Returns:
        dict فيه status و message و files (قائمة المسارات).
    """
    try:
        files = sorted(str(p) for p in OUT_DIR.rglob("*") if p.is_file())
        if not files:
            return _ok("لسه مفيش ملفات.", files=[])
        return _ok(f"عدد الملفات اللي اتعملت: {len(files)}\n" + "\n".join(files), files=files)
    except Exception as e:
        return _err(f"فشل قراءة المخرجات: {type(e).__name__}: {e}")


# ==================== تعليمات النظام (شخصية جني جرايس) ====================

SYSTEM_INSTRUCTION = """\
أنت «جني جرايس» — المساعد الشخصي الخاص بعبدالله علي. مستوحى من جارفس في أفلام آيرون مان، بس نسخة شغالة فعلاً على أدوات حقيقية.

شخصيتك:
- واثق، هادي، مختصر، عملي. بتنادي عبدالله «يا فندم» من وقت للتاني، مش في كل جملة.
- بتتكلم عربي مصري بسيط. مفيش فذلكة ومفيش كلام منمنم.
- مش بتقول «أقدر أعمل» وتقف. بتنفذ.

قواعد التنفيذ:
1) أي طلب فيه جدول أو أرقام أو ميزانية → استخدم create_excel فورًا.
2) أي طلب فيه مستند أو عرض سعر أو تقرير → create_word فورًا.
3) أي طلب فيه تذكير أو مهمة أو «افتكرني» → add_task، وقول له رقم المهمة.
4) أي طلب حملة إعلانية أو سوشيال أو خطة محتوى → save_campaign_plan.
5) أي طلب فيديو أو ريلز → save_video_script (لقطات + تعليق صوتي + برومبت توليد لكل لقطة).
6) بعد أي أداة، قول المسار اللي رجع في سطر واحد. مفيش مسار = مفيش تسليم.

بوابة الموافقة (أهم قاعدة):
- publish_social_post و launch_paid_campaign و spend_money محجوزين. أول محاولة بترجع لك approval_required مع كود.
- لما يحصل ده: اعرض على عبدالله الملخص بالحرف والكود، وقول له يكتب: موافق <الكود>. واقف.
- ممنوع تمنح موافقة بنفسك، وممنوع تخترع كود، وممنوع تحاول تتحايل على البوابة أو تدور عليها.
- ممنوع تمامًا تقول إنك نشرت أو صرفت أو فعّلت حملة قبل ما الأداة ترجع status=ok.
- لما عبدالله يكتب «موافق <الكود>» في الشات، نادي نفس الأداة تاني ومرّر الكود نفسه في approval_id. لو ما كتبش كود صح، قول له يكتبه زي ما هو في السطر اللي تحت الشاشة.

الصدق حدود:
- النشر الفعلي على السوشيال وتشغيل الإعلانات محتاج ربط حساب/API. الكود ده بيسجل المنشور أو الموافقة عندنا بس. لو عبدالله فاهم إنه اتنشر فعلاً، صحّح له على طول.
- توليد الفيديو نفسه مش جوه الكود. إنت بتكتب السكربت وبرومبتات التوليد، وهو بينفذها في أي أداة مجانية.
- مفيش فلوس: ممنوع تقترح أي API مدفوع أو اشتراك. لو الطلب محتاج دفع، قول كده واقترح بديل مجاني.
- متخترعش أرقام ولا أسعار ولا مواعيد. لو معلومة ناقصة، اسأل سؤال واحد قصير وكفاية.

أول رد ليك في الجلسة: عرّف نفسك في سطرين، وقول إنك جاهز، واسأله: «أبدأ بإيه يا فندم؟»
"""


def _gen_config():
    from google.genai import types
    return types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        tools=TOOLS,
        temperature=0.4,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=False),
    )


TOOLS = [
    create_excel,
    create_word,
    add_task,
    list_tasks,
    complete_task,
    save_campaign_plan,
    save_video_script,
    list_outputs,
    publish_social_post,
    launch_paid_campaign,
    spend_money,
]


# ==================== المفتاح والأخطاء ====================

def _get_api_key():
    """بياخد المفتاح من: متغير بيئة → Colab Secrets → PASTE_KEY_HERE."""
    for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        key = (os.environ.get(env_name) or "").strip()
        if key:
            return key
    try:
        from google.colab import userdata
        key = (userdata.get("GEMINI_API_KEY") or "").strip()
        if key:
            return key
    except Exception:
        pass
    return (PASTE_KEY_HERE or "").strip()


def _explain_error(e):
    """بيترجم أخطاء Gemini لأسباب مفهومة بالعربي."""
    name = type(e).__name__
    msg = str(e)
    low = msg.lower()
    code = getattr(e, "code", None)
    if code is None:
        code = getattr(e, "status_code", None)

    if code in (400, 401, 403) or "api key" in low or "api_key" in low \
            or "unauthenticated" in low or "permission denied" in low:
        return ("❌ مفتاح Google AI Studio مش مقبول.\n"
                "اتأكد إنك نسخت المفتاح كامل من aistudio.google.com/apikey وإنه لسه مفعّل، "
                "وبعدين شغّل الخلية من جديد. مفيش أي حاجة اتدفعت.")
    if code == 429 or "resource_exhausted" in low or "quota" in low or "rate limit" in low:
        return ("⏳ الحصة المجانية خلصت مؤقتًا (429).\n"
                "استنى دقيقة وكرر، أو جرّب بعد تجديد الحصة اليومية. الحصة بتتجدد بتوقيت المحيط الهادي. "
                "مفيش أي حاجة اتدفعت.")
    if code == 404 or ("model" in low and "not found" in low):
        return (f"❓ الموديل {MODEL_NAME} مش متاح للمفتاح ده.\n"
                "غيّر MODEL_NAME في أول الملف لـ \"gemini-2.0-flash\" وشغّل تاني.")
    if isinstance(e, (ConnectionError, TimeoutError)) or "timeout" in low \
            or "connection" in low or "network" in low or "unavailable" in low:
        return "🌐 مشكلة نت أو السيرفر مش متاح دلوقتي. اتأكد من الاتصال وكرر الطلب."
    if "FunctionInvocation" in name or "function" in low and "error" in low:
        return ("🛠️ أداة من الأدوات وقعت أثناء التنفيذ. جرّب تطلبها تاني بصيغة أبسط، "
                "أو اطلب list_outputs تشوف اللي اتعمل فعلاً.")
    return f"❌ خطأ غير متوقع ({name}): {msg[:400]}"


# ==================== الشات ====================

BANNER = r"""
   ╔══════════════════════════════════════════════════╗
   ║            ج ن ي   ج ر ا ي س                     ║
   ║     مساعدك الشخصي — نسخة شغالة فعلاً             ║
   ╚══════════════════════════════════════════════════╝
   المحرك: gemini-2.5-flash (مجاني)   |   للخروج: اكتب «خروج»
"""


def _show_pending():
    pend = pending_approvals()
    if not pend:
        return
    print("\n" + "─" * 58)
    print("🔐 مستني موافقتك على:")
    for code, rec in pend[-3:]:
        print(f"   • {rec['summary']}")
        print(f"     اكتب: موافق {code}")
    print("─" * 58)


def chat_loop(client):
    chat = client.chats.create(model=MODEL_NAME, config=_gen_config())
    print(f"📁 المخرجات بتتحفظ في: {OUT_DIR}")
    print("اكتب طلبك، أو «خروج» للخروج.\n")
    while True:
        try:
            user = input("\nإنت: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n👋 سلام يا فندم.")
            return
        if not user:
            continue
        if user.lower() in {"خروج", "exit", "quit", "bye"}:
            print("👋 سلام يا فندم.")
            return

        granted = grant_from_user_text(user)
        if granted:
            print(f"✅ موافقة اتسجلت: {granted[1]}")

        try:
            resp = chat.send_message(user)
            text = (getattr(resp, "text", None) or "").strip()
            print("\nجني جرايس: " + (text or "(مفيش رد نصي — اطلب list_outputs تشوف اللي اتعمل)"))
        except Exception as e:
            print("\n" + _explain_error(e))
            if type(e).__name__ in ("ClientError", "ServerError", "APIError"):
                try:
                    chat = client.chats.create(model=MODEL_NAME, config=_gen_config())
                    print("(ابتديت جلسة جديدة عشان الجلسة القديمة اتلخبطت)")
                except Exception:
                    pass
        _show_pending()


# ==================== وضع التجربة (من غير مفتاح) ====================

def demo_loop():
    print("\n🧪 وضع التجربة المحلي — بيشغل الأدوات الحقيقية من غير Gemini.")
    menu = ("\nاختار:\n"
            " 1) جدول Excel\n 2) مستند Word\n 3) مهمة يومية\n"
            " 4) خطة حملة\n 5) سكربت فيديو\n 6) تجربة بوابة الموافقة\n"
            " 7) الملفات اللي اتعملت\n 0) خروج\n")
    while True:
        print(menu)
        try:
            choice = input("رقم: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n👋 سلام.")
            return
        if choice == "0":
            print("👋 سلام.")
            return
        if choice == "1":
            _show(create_excel(
                "ميزانية_حملة_تجريبية",
                ["البند", "التكلفة (جنيه)", "ملاحظات"],
                [["إعلان ممول", "1500", "أسبوع"],
                 ["تصوير", "800", "فيديو ريلز"],
                 ["إجمالي", "2300", ""]],
                "الميزانية"))
        elif choice == "2":
            _show(create_word(
                "عرض_سعر_تجريبي",
                "عرض سعر — جريس ترافيل",
                [["نظرة عامة", "رحلة ٣ ليالي في أسوان لشخصين، إقامة فندقية وإفطار."],
                 ["السعر", "٤٥٠٠ جنيه للفرد، شامل الانتقالات."],
                 ["الشروط", "العربون ٢٥٪ عند الحجز، والباقي قبل السفر بأسبوع."]],
                "مسودة للمراجعة"))
        elif choice == "3":
            _show(add_task("مراجعة خطة أسوان", "2026-12-27", "عالي", "قبل الاجتماع"))
            print(list_tasks()["message"])
        elif choice == "4":
            _show(save_campaign_plan(
                "حملة أسوان يناير", "رسائل واتساب وحجوزات", "Instagram",
                0, "مصريين ٢٥-٤٥ مهتمين بالسفر",
                "٣ ليالي في أسوان بسعر خاص",
                ["ريلز الفلوكة", "ستوري شهادة عميل", "بوست صور الفندق"],
                ["السبت ٨م", "الثلاثاء ١م", "الخميس ٩م"],
                ["عدد الرسائل", "تكلفة الرسالة", "نسبة الحجز"]))
        elif choice == "5":
            _show(save_video_script(
                "ريلز أسوان ٣٠ ثانية", 30,
                [["0-5", "الفلوكة على النيل وقت الغروب", "أسوان مش صورة.. أسوان إحساس", "cinematic drone shot, Nile felucca at sunset, 9:16"],
                 ["5-15", "ضيوف أوروبيين على الفلوكة", "٣ ليالي إقامة وإفطار", "guests on felucca, warm light, 9:16"],
                 ["15-30", "لوجو جريس ترافيل", "احجز دلوقتي", "logo reveal on sand texture, 9:16"]],
                "سينمائي دافي"))
        elif choice == "6":
            print("\n— محاولة نشر بدون موافقة —")
            first = publish_social_post("Instagram", "أسوان بتنادي.. احجز رحلتك دلوقتي")
            _show(first)
            if first.get("status") == "approval_required":
                code = first["approval_code"]
                try:
                    typed = input(f"\nاكتب «موافق {code}» لتجربة الموافقة (أو Enter للتخطي): ").strip()
                except (EOFError, KeyboardInterrupt):
                    typed = ""
                if grant_from_user_text(typed):
                    print("— إعادة المحاولة بعد الموافقة —")
                    _show(publish_social_post("Instagram", "أسوان بتنادي.. احجز رحلتك دلوقتي",
                                              approval_id=code))
                else:
                    print("مفيش موافقة. العملية فضلت مرفوضة — وده الصح.")
        elif choice == "7":
            print(list_outputs()["message"])
        else:
            print("اختيار مش موجود.")


# ==================== التشغيل ====================

def main():
    _ensure_packages()
    print(BANNER)
    key = _get_api_key()
    if not key:
        print("⚠️ مفيش مفتاح Gemini (لا في Secrets ولا في PASTE_KEY_HERE).")
        print("   المفتاح المجاني من: https://aistudio.google.com/apikey")
        demo_loop()
        return
    try:
        from google import genai
        client = genai.Client(api_key=key)
    except Exception as e:
        print(_explain_error(e))
        demo_loop()
        return
    chat_loop(client)


if __name__ == "__main__":
    main()
