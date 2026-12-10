#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把旧 WorkBuddy 账号的本地会话/定时任务改归属到当前账号。

默认 dry-run，只打印影响行数；加 --apply 才真正写库（写前自动一致快照备份）。

用法：
    python migrate.py --old a1b2c3d4 --new e5f6a7b8            # 演习
    python migrate.py --old a1b2c3d4 --new e5f6a7b8 --apply     # 执行

原理：WorkBuddy 的会话数据不按账号分目录存放，只在 sessions/spaces/automations
里有个 user_id 字段。换账号后界面按当前 user_id 过滤，旧数据"看不见"但没删。
把这些行改到新 user_id，重启客户端即可看到。

不改动：会话正文 projects/*/*.jsonl（不按账号存，无需搬）。
默认不迁来源为 cloud/teams 的会话（那是云端绑在旧账号上的）。
默认不动 automations：旧账号的任务通常已停摆或已软删，硬改 owner 会和新建的任务重名重复执行，
正确做法是在客户端里重建一条、再删旧的；确实要整行搬过去加 --with-automations。
"""
import argparse
import datetime
import json
import sqlite3
import sys
from pathlib import Path

WB = Path.home() / ".workbuddy"
DB = WB / "workbuddy.db"
BACKUP_ROOT = Path(__file__).resolve().parent.parent / "backups"


def connect(writable=False):
    if not DB.exists():
        sys.exit("找不到数据库：" + str(DB))
    con = sqlite3.connect(str(DB), timeout=30)  # 正常模式：能读到 WAL
    con.execute("PRAGMA busy_timeout=30000")
    return con


def table_exists(con, name):
    return bool(con.execute("select 1 from sqlite_master where type='table' and name=?", (name,)).fetchone())


def columns(con, table):
    return [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]


def resolve(con, prefix):
    """前缀 -> 唯一全 UUID。库里没有就退到账号目录名。"""
    p = prefix.strip()
    if len(p) == 36 and p.count("-") == 4:
        return p
    cand = [r[0] for r in con.execute("select distinct user_id from sessions where user_id like ?", (p + "%",))]
    cand += [r[0] for r in con.execute("select distinct user_id from spaces where user_id like ?", (p + "%",))] if table_exists(con, "spaces") else []
    cand = list(dict.fromkeys(cand))
    if len(cand) == 1:
        return cand[0]
    if not cand:
        for d in WB.glob("user-*-personal"):
            uid = d.name[5:].rsplit("-personal", 1)[0]
            if uid.startswith(p):
                cand.append(uid)
    if len(cand) == 1:
        return cand[0]
    sys.exit("账号前缀 %r 命中 %d 个，请写长一点：\n  %s" % (prefix, len(cand), "\n  ".join(cand)))


def snapshot(con, note):
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = BACKUP_ROOT / ("workbuddy-%s-%s.db" % (note, stamp))
    bk = sqlite3.connect(str(dst))
    con.backup(bk)  # 一致快照，含 WAL 已提交内容
    bk.close()
    return dst


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", required=True, help="旧账号 UUID 或前缀")
    ap.add_argument("--new", required=True, help="当前账号 UUID 或前缀")
    ap.add_argument("--apply", action="store_true", help="真正写库；不加只演习")
    ap.add_argument("--spaces", choices=["merge", "move"], default="merge",
                    help="merge=会话挂到新账号现有 space（默认）；move=连 spaces 表一起迁")
    ap.add_argument("--include-cloud", action="store_true",
                    help="连 cloud/teams 来源的会话也迁（默认保留在旧账号，避免和云端冲突）")
    ap.add_argument("--with-automations", action="store_true",
                    help="连定时任务一起改归属（默认跳过：同名任务会重复执行，优先在客户端重建）")
    a = ap.parse_args()

    con = connect()
    old = resolve(con, a.old)
    new = resolve(con, a.new)
    if old == new:
        sys.exit("旧账号和新账号是同一个，无事可做")

    print("旧账号:", old)
    print("新账号:", new)

    if not table_exists(con, "sessions"):
        sys.exit("没有 sessions 表，数据库可能不是预期的那个")

    new_space = None
    if table_exists(con, "spaces"):
        row = con.execute("select id from spaces where user_id=?", (new,)).fetchone()
        new_space = row[0] if row else None
    if a.spaces == "merge" and not new_space:
        sys.exit("新账号没有 space，改用 --spaces move 或先在客户端打开一次工作区")
    print("新账号 space:", new_space or "(不适用)")

    old_spaces = []
    if table_exists(con, "spaces"):
        old_spaces = [r[0] for r in con.execute("select id from spaces where user_id=?", (old,))]
    print("旧账号 space:", old_spaces or "(无)")
    print()

    has_transport = "transport" in columns(con, "sessions")
    src_filter = "user_id=?"
    src_args = [old]
    if has_transport and not a.include_cloud:
        src_filter += " and (transport is null or transport='local')"

    plan = []
    plan.append(("sessions.user_id", "select count(*) from sessions where " + src_filter, tuple(src_args)))
    if old_spaces and new_space:
        ph = ",".join("?" * len(old_spaces))
        if a.spaces == "merge":
            plan.append(("sessions.space_id", "select count(*) from sessions where space_id in (%s)" % ph, tuple(old_spaces)))
    if a.spaces == "move" and table_exists(con, "spaces"):
        plan.append(("spaces.user_id", "select count(*) from spaces where user_id=?", (old,)))
    auto_note = None
    if table_exists(con, "automations"):
        col = "owner_user_id" if "owner_user_id" in columns(con, "automations") else "user_id"
        alive = " and (deleted_at is null or deleted_at='')" if "deleted_at" in columns(con, "automations") else ""
        n_alive = con.execute("select count(*) from automations where %s=?%s" % (col, alive), (old,)).fetchone()[0]
        if a.with_automations:
            plan.append(("automations." + col, "select count(*) from automations where %s=?" % col, (old,)))
        else:
            auto_note = n_alive
    if a.with_automations and table_exists(con, "automation_delivery_outbox"):
        plan.append(("outbox.owner_user_id",
                     "select count(*) from automation_delivery_outbox where owner_user_id=?", (old,)))

    print("=== 影响范围 ===")
    for label, sql, args in plan:
        print("  %-26s %d 行" % (label, con.execute(sql, args).fetchone()[0]))
    kept = con.execute("select count(*) from sessions where user_id=? and transport in ('cloud','teams')", (old,)).fetchone()[0] if has_transport else 0
    if kept and not a.include_cloud:
        print("  保留在旧账号（云端来源）      %d 行" % kept)
    if auto_note is not None:
        print("  跳过 automations              %d 条有效任务" % auto_note)
        print("  定时任务不要改 owner 硬迁：同名任务会重复执行。正确做法是在客户端里")
        print("  重建一条归当前账号的任务，再把旧的那条删掉。确实要把整行搬过去，加 --with-automations。")
    print()

    if not a.apply:
        print("这是演习。确认无误后加 --apply 执行。")
        con.close()
        return

    bak = snapshot(con, old[:8] + "_to_" + new[:8])
    print("已备份:", bak)

    con.execute("BEGIN IMMEDIATE")
    changes = {}
    changes["sessions.user_id"] = con.execute(
        "update sessions set user_id=? where %s" % src_filter, (new, *src_args)
    ).rowcount
    if old_spaces and new_space and a.spaces == "merge":
        ph = ",".join("?" * len(old_spaces))
        changes["sessions.space_id"] = con.execute(
            "update sessions set space_id=? where space_id in (%s)" % ph, (new_space, *old_spaces)
        ).rowcount
    if old_spaces and new_space and a.spaces == "move":
        # 旧 space 归属新账号，会话不用改 space_id，分组原样保留
        changes["spaces.user_id"] = con.execute("update spaces set user_id=? where user_id=?", (new, old)).rowcount
    if a.with_automations and table_exists(con, "automations"):
        col = "owner_user_id" if "owner_user_id" in columns(con, "automations") else "user_id"
        changes["automations." + col] = con.execute(
            "update automations set %s=? where %s=?" % (col, col), (new, old)
        ).rowcount
    if a.with_automations and table_exists(con, "automation_delivery_outbox"):
        changes["outbox.owner_user_id"] = con.execute(
            "update automation_delivery_outbox set owner_user_id=? where owner_user_id=?", (new, old)
        ).rowcount
    con.commit()

    print("integrity_check:", con.execute("pragma integrity_check").fetchone()[0])
    print("changes:", json.dumps(changes, ensure_ascii=False))
    total, alive = con.execute(
        "select count(*), sum(case when deleted_at is null or deleted_at=-1 then 1 else 0 end) "
        "from sessions where user_id=?", (new,)
    ).fetchone()
    print("新账号现在有 %d 条会话，其中 %d 条有效" % (total, alive or 0))

    idx = set(p.stem for p in (WB / "projects").glob("*/*.jsonl"))
    sample = [r[0] for r in con.execute(
        "select id from sessions where user_id=? and (deleted_at is null or deleted_at=-1) "
        "order by last_activity_at desc limit 20", (new,))]
    print("抽样 %d 条，正文存在 %d 条" % (len(sample), sum(1 for i in sample if i in idx)))
    con.close()

    print()
    print("!" * 60)
    print("必须完全退出 WorkBuddy 客户端再重新打开，侧边栏才会刷出这些会话。")
    print("界面列表在渲染进程内存里，只改库不重启看不到任何变化。")
    print("如需回滚：关掉客户端，把备份覆盖回")
    print("  " + str(DB))
    print("!" * 60)


if __name__ == "__main__":
    main()
