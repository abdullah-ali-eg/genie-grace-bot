#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بيبني skills/catalog.json من ملفات SKILL.md (skills/jobs + skills/video)
أو من جرد جاهز بصيغة JSON/Markdown.

الاستخدام:
  python3 tools/build_catalog.py                    # من ملفات SKILL.md
  python3 tools/build_catalog.py --extra inventory.md --group "من الجرد"
  python3 tools/build_catalog.py --json inventory.json
"""
import argparse
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _frontmatter(raw):
    out = {}
    if not raw.startswith("---"):
        return out, raw
    end = raw.find("\n---", 3)
    if end < 0:
        return out, raw
    for line in raw[3:end].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out, raw[end + 4:].lstrip("\n")


def _steps(body):
    steps, on = [], False
    for line in body.splitlines():
        if re.match(r"^##\s*(الخطوات|Steps)", line):
            on = True
            continue
        if on and line.startswith("##"):
            break
        if on:
            m = re.match(r"^\s*(?:\d+[.)]|[-•])\s+(.+)", line)
            if m:
                steps.append(m.group(1).strip())
    return steps


def from_skill_files():
    out = []
    for sub, group in (("skills/jobs", "مهام"), ("skills/video", "مونتاج وفيديو")):
        base = os.path.join(ROOT, sub)
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            path = os.path.join(base, name, "SKILL.md")
            if not os.path.isfile(path):
                continue
            raw = open(path, encoding="utf-8").read()
            meta, body = _frontmatter(raw)
            trig = [t.strip() for t in re.split(r"[,،]", meta.get("triggers", "")) if t.strip()]
            out.append({"name": meta.get("name") or name, "group": group,
                        "desc": meta.get("description", ""), "trigger": trig,
                        "steps": _steps(body)})
    return out


def from_md(path, group="من الجرد"):
    """جرد Markdown: كل مهارة عنوان (##/###) وتحته «امتى» و«الخطوات»."""
    out, cur = [], None
    for line in open(path, encoding="utf-8"):
        m = re.match(r"^#{2,4}\s*(?:\d+[.)]\s*)?(.+?)\s*$", line)
        if m:
            if cur and cur["name"]:
                out.append(cur)
            cur = {"name": m.group(1).strip(" *|"), "group": group, "desc": "",
                   "trigger": [], "steps": []}
            continue
        if cur is None:
            continue
        s = line.strip()
        if not s:
            continue
        low = s.lower()
        if low.startswith(("امتى", "متى", "trigger", "when")) or "امتى تتشغل" in low:
            cur["trigger"] = [t.strip(" .:-") for t in re.split(r"[,،/]", s.split(":", 1)[-1]) if t.strip()]
        elif re.match(r"^(?:\d+[.)]|[-•*])\s+", s):
            cur["steps"].append(re.sub(r"^(?:\d+[.)]|[-•*])\s+", "", s))
        elif not cur["desc"] and len(s) > 12:
            cur["desc"] = s[:200]
    if cur and cur["name"]:
        out.append(cur)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--extra", help="ملف جرد Markdown")
    ap.add_argument("--json", help="ملف جرد JSON")
    ap.add_argument("--group", default="من الجرد")
    ap.add_argument("--out", default=os.path.join(ROOT, "skills", "catalog.json"))
    a = ap.parse_args()

    skills = from_skill_files()
    if a.extra:
        skills += from_md(a.extra, a.group)
    if a.json:
        data = json.load(open(a.json, encoding="utf-8"))
        rows = data if isinstance(data, list) else data.get("skills", [])
        for r in rows:
            skills.append({"name": r.get("name", ""), "group": r.get("group", a.group),
                           "desc": r.get("desc") or r.get("description", ""),
                           "trigger": r.get("trigger") or r.get("triggers") or [],
                           "steps": r.get("steps") or []})

    seen, clean = set(), []
    for s in skills:
        n = s["name"].strip()
        if not n or n in seen:
            continue
        seen.add(n)
        clean.append({"name": n, "group": s.get("group", ""), "desc": s.get("desc", "")[:240],
                      "trigger": [t for t in s.get("trigger", []) if t][:12],
                      "steps": [x for x in s.get("steps", []) if x][:10]})

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(clean, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"catalog: {len(clean)} skills -> {a.out}")
    for s in clean:
        print(" -", s["group"], "|", s["name"], "|", len(s["steps"]), "steps")


if __name__ == "__main__":
    main()
