#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""按关键词在会话正文里搜索，并把命中会话导出成 Markdown。

正文就在 ~/.workbuddy/projects/<workspace>/<sessionId>.jsonl，不按账号分目录，
所以即使换了账号、侧边栏看不见，内容也一直在这。

用法：
    python scan_text.py 地球演化
    python scan_text.py narration-video 可行性 --limit 10
    python scan_text.py 鹈鹕 --export "E:/AI/workbuddy/导出会话"
    python scan_text.py --session 049d3802 --export "..."   # 整条导出，不筛关键词
"""
import argparse
import datetime
import json
import re
import sqlite3
import sys
from pathlib import Path

WB = Path.home() / ".workbuddy"
DB = WB / "workbuddy.db"
PROJECTS = WB / "projects"

RE_REMINDER = re.compile(r"<system-reminder.*?</system-reminder>", re.S)
RE_IDENT = re.compile(r"<identity_context>.*?</identity_context>", re.S)
RE_BLOCK = re.compile(r"<(?P<tag>user_info|project_context|project_layout|connector-status|memory_system|"
                      r"working_memory_content|user_memory|compact-summary).*?</(?P=tag)>", re.S)


def strip_noise(txt):
    """去掉客户端注入的系统上下文，只留用户/助手真正说的话。"""
    for rx in (RE_REMINDER, RE_IDENT, RE_BLOCK):
        txt = rx.sub("", txt)
    return re.sub(r"\n{3,}", "\n\n", txt).strip()


def body_text(content):
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") in ("input_text", "text", "output_text"):
            out.append(b.get("text", ""))
        elif isinstance(b, str):
            out.append(b)
    return "".join(out)


def load_turns(path):
    """返回 [(role, text)]，已剥离注入块并按调用关系合并。"""
    turns = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("type") != "message":
                    continue
                role = r.get("role")
                txt = strip_noise(body_text(r.get("content")))
                if not txt:
                    continue
                if turns and turns[-1][0] == role:
                    turns[-1][1] += "\n" + txt   # 同一轮的多段合并
                else:
                    turns.append([role, txt])
    except Exception as e:
        print("  读失败 %s: %s" % (path.name, e), file=sys.stderr)
    return [(r, t) for r, t in turns]


def titles():
    d = {}
    if DB.exists():
        try:
            con = sqlite3.connect(str(DB), timeout=15)
            con.execute("PRAGMA busy_timeout=15000")
            for i, t, la in con.execute("select id, title, last_activity_at from sessions"):
                d[i] = (t or "", la or 0)
            con.close()
        except Exception:
            pass
    return d


def fmt_ts(ms):
    try:
        return datetime.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def find_snippet(text, kws, width=160):
    for kw in kws:
        p = text.find(kw)
        if p >= 0:
            a = max(0, p - width // 2)
            return text[a:a + width].replace("\n", " ")
    return text[:width].replace("\n", " ")


def export_md(path, turns, title, meta, outdir):
    outdir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[\\/:*?\"<>|\r\n]+", "_", title or "未命名")[:60]
    out = outdir / ("%s_%s.md" % (path.stem[:8], safe))
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write("# %s\n\n" % (title or "(无标题)"))
        f.write(meta + "\n\n---\n\n")
        for role, text in turns:
            who = {"user": "我", "assistant": "助手"}.get(role, role or "?")
            f.write("## %s\n\n%s\n\n" % (who, text))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("keywords", nargs="*", help="关键词，任一命中即算")
    ap.add_argument("--session", help="只看某条会话（ID 前缀）")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--export", help="把命中会话导出成 Markdown 到这个目录")
    ap.add_argument("--min-turns", type=int, default=1, help="跳过轮次少于 N 的会话")
    a = ap.parse_args()

    if not PROJECTS.is_dir():
        sys.exit("找不到正文目录：" + str(PROJECTS))
    if not a.keywords and not a.session:
        sys.exit("给个关键词，或用 --session 指定会话")

    tmap = titles()
    files = sorted(PROJECTS.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if a.session:
        files = [p for p in files if p.stem.startswith(a.session)]
        if not files:
            sys.exit("找不到会话 " + a.session)

    kws = [k for k in a.keywords if k]
    hits = []
    print("扫描 %d 个会话文件…" % len(files))
    for p in files:
        turns = load_turns(p)
        if len(turns) < a.min_turns:
            continue
        if kws:
            blob = "\n".join(t for _, t in turns)
            cnt = sum(blob.count(k) for k in kws)
            if cnt == 0:
                continue
            snippet = find_snippet(blob, kws)
        else:
            cnt, snippet = -1, ""
        title, la = tmap.get(p.stem, ("", 0))
        hits.append((p, turns, title, la, cnt, snippet))

    hits.sort(key=lambda x: x[3], reverse=True)
    print("命中 %d 条 (显示前 %d)\n" % (len(hits), min(len(hits), a.limit)))
    outdir = Path(a.export) if a.export else None
    for p, turns, title, la, cnt, snip in hits[: a.limit]:
        print("%s | %2d 轮 | %-40s | %s" % (fmt_ts(la) or "?", len(turns), (title or "(无标题)")[:40], p.stem))
        if snip:
            print("      … " + snip)
        if outdir:
            meta = "会话 ID: `%s`\n最近活动: %s\n来源: %s" % (p.stem, fmt_ts(la), p)
            f = export_md(p, turns, title, meta, outdir)
            print("      导出 →", f)
    if outdir and hits:
        print("\n共导出 %d 个 md 到 %s" % (min(len(hits), a.limit), outdir))


if __name__ == "__main__":
    main()
