#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WorkBuddy 账号体检：这台机器上有哪些账号、各自留着多少会话、正文在不在。

用法：
    python inspect.py                # 全部账号概览
    python inspect.py --user a1b2c3d4  # 只看某个账号（前缀即可），列出它全部会话

只读，不做任何修改。数据库用正常模式打开（会读到 WAL 里已提交的数据），
绝不要用 mode=ro 的只读 URI 去判断"表是空的"。
"""
import argparse
import datetime
import json
import sqlite3
import sys
from pathlib import Path

WB = Path.home() / ".workbuddy"
DB = WB / "workbuddy.db"


def ts(ms):
    if not ms or ms < 0:
        return ""
    try:
        return datetime.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def connect():
    if not DB.exists():
        sys.exit("找不到数据库：" + str(DB))
    con = sqlite3.connect(str(DB), timeout=30)  # 正常模式，非 mode=ro
    con.execute("PRAGMA busy_timeout=30000")
    return con


def table_exists(con, name):
    return bool(
        con.execute(
            "select 1 from sqlite_master where type='table' and name=?", (name,)
        ).fetchone()
    )


def columns(con, table):
    return [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]


def jsonl_index():
    """session id -> 正文 jsonl 路径（projects/<workspace>/<sid>.jsonl）。"""
    idx = {}
    root = WB / "projects"
    if not root.is_dir():
        return idx
    for p in root.glob("*/*.jsonl"):
        idx.setdefault(p.stem, p)
    return idx


def dir_accounts():
    """~/.workbuddy 下出现过的账号目录。"""
    seen = set()
    for d in WB.glob("user-*-personal"):
        name = d.name
        if name.startswith("user-"):
            seen.add(name[len("user-"):].rsplit("-personal", 1)[0])
    for d in WB.iterdir():
        if d.is_dir() and len(d.name) == 36 and d.name.count("-") == 4:
            seen.add(d.name)
    return sorted(seen)


def cmd_overview(con):
    print("数据库:", DB, " 大小 %.1f MB" % (DB.stat().st_size / 1048576))
    print("integrity_check:", con.execute("pragma integrity_check").fetchone()[0])
    print("sqlite 版本:", sqlite3.sqlite_version, "（backup 需要 >= 3.27）")
    print()

    total = con.execute("select count(*) from sessions").fetchone()[0]
    print("sessions 总行数:", total)
    if total == 0:
        print("!! 0 行不正常。确认不是用 mode=ro 打开、且没有别的进程正在写。")
    print()

    rows = list(
        con.execute(
            "select user_id, count(*), "
            "sum(case when deleted_at is null or deleted_at=-1 then 1 else 0 end), "
            "max(last_activity_at) from sessions group by 1 order by 4 desc"
        )
    )
    print("=== 按账号 ===")
    for uid, n, alive, last in rows:
        print("  %s  共 %3d 条  有效 %3d 条  最近 %s" % (uid, n, alive or 0, ts(last)))
    print()

    print("=== spaces 表 ===")
    if table_exists(con, "spaces"):
        for r in con.execute("select id, user_id, name, status from spaces"):
            print("  space=%s  user=%s  name=%s  status=%s" % r)
    else:
        print("  （没有 spaces 表）")
    print()

    if table_exists(con, "automations"):
        print("=== automations（定时任务） ===")
        cols = columns(con, "automations")
        owner = "owner_user_id" if "owner_user_id" in cols else "user_id"
        now = datetime.datetime.now().timestamp() * 1000
        for r in con.execute(
            "select id, name, status, %s, deleted_at, next_run_at, last_run_at from automations "
            "order by created_at" % owner
        ):
            aid, name, st, ow, dele, nxt, lastr = r
            if dele:
                state = "已删除"
            elif nxt and nxt < now:
                state = "调度已停"
            elif st == "ACTIVE":
                state = "在跑"
            else:
                state = st or "?"
            print(
                "  %s | %-18s | %-6s | owner=%s | 下次 %s | 上次 %s"
                % (aid[:8], (name or "")[:18], state, (ow or "")[:8], ts(nxt) or "-", ts(lastr) or "从未")
            )
        print("  判活不要只看 status：软删的行 status 仍是 ACTIVE 但 deleted_at 非空；")
        print("  停摆的行 next_run_at 早于今天。换账号后剩下的旧 owner 任务通常都是这两种。")
        print()

    # 正文核对
    idx = jsonl_index()
    print("=== 会话正文是否存在（projects/*/*.jsonl） ===")
    print("  磁盘上共 %d 个 jsonl" % len(idx))
    for uid, n, alive, last in rows:
        ids = [
            r[0]
            for r in con.execute(
                "select id from sessions where user_id=? and (deleted_at is null or deleted_at=-1) "
                "order by last_activity_at desc limit 40",
                (uid,),
            )
        ]
        if not ids:
            continue
        have = sum(1 for i in ids if i in idx)
        print("  %s  抽样 %d 条，正文存在 %d 条" % (uid, len(ids), have))
    print()

    print("=== 账号目录（~/.workbuddy 下） ===")
    for uid in dir_accounts():
        mem = WB / ("user-%s-personal" % uid) / "MEMORY.md"
        snap = WB / uid / "sidebar-list-snapshot.json"
        print(
            "  %s  MEMORY.md=%s  sidebar快照=%s"
            % (uid, "有" if mem.exists() else "无", "有" if snap.exists() else "无")
        )


def cmd_user(con, prefix):
    # 用前缀在库里定位全 UUID
    uids = [r[0] for r in con.execute("select distinct user_id from sessions where user_id like ?", (prefix + "%",))]
    for d in dir_accounts():
        if d.startswith(prefix) and d not in uids:
            uids.append(d)
    if not uids:
        sys.exit("没有以 %s 开头的账号" % prefix)
    if len(uids) > 1:
        print("!! 前缀命中多个账号，请写长一点：")
        for u in uids:
            print("   ", u)
        return

    uid = uids[0]
    print("账号:", uid)
    print()
    rows = list(
        con.execute(
            "select id, title, status, space_id, transport, conversation_origin, "
            "created_at, last_activity_at, deleted_at from sessions "
            "where user_id=? order by last_activity_at desc",
            (uid,),
        )
    )
    print("共 %d 条会话（含已删除）" % len(rows))
    print()
    idx = jsonl_index()
    for i, t, st, sp, tr, org, ca, la, da in rows:
        flag = "已删" if da else (st or "")
        mark = "正文" if i in idx else "无正文"
        print(
            "%s | %-8s | %-6s | %-10s | %-42s | %s"
            % (ts(la), flag[:8], mark, tr or "-", (t or "(无标题)")[:42], i)
        )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", help="只看某个账号，可写 UUID 前缀")
    a = ap.parse_args()
    con = connect()
    try:
        if a.user:
            cmd_user(con, a.user.strip())
        else:
            cmd_overview(con)
    finally:
        con.close()


if __name__ == "__main__":
    main()
