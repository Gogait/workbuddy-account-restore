---
name: workbuddy-account-restore
description: WorkBuddy 换了登录账号、重装或切换用户后，侧边栏的会话全都不见了、旧账号的聊天记录和定时任务要找回来时使用。做本机数据库的账号归属迁移、清点机器上到底有几个账号、按关键词从 projects 里的会话正文翻出原文并导出 Markdown。不处理换电脑后只存在于云端的会话。
---

# WorkBuddy 换账号后找回旧账号数据

## 这是不是你遇到的情况

症状：换了 WorkBuddy 登录账号，侧边栏只剩一两条会话，之前几十条全不见了；或者界面上某些定时任务消失了。`C:\Users\<用户名>\.workbuddy\` 下能看到多个 `user-<uuid>-personal` 目录。

真相：会话是按 `user_id` 存在本机 SQLite 里的，换账号只是换了过滤条件。**数据没有删，只是在当前账号下看不见。** 改回归属就能全部回来。

## 数据地图

| 内容 | 位置 | 换账号后的状态 |
| --- | --- | --- |
| 会话元数据（标题、状态、space、归属） | `<HOME>\.workbuddy\workbuddy.db` 的 `sessions` 表 | 还在，`user_id` 是旧账号 |
| 空间 | 同库 `spaces` 表 | 还在，挂在旧账号下 |
| 定时任务 | 同库 `automations`、`automation_delivery_outbox` | 还在，`owner_user_id` 是旧账号 |
| **会话正文** | `<HOME>\.workbuddy\projects\<工作区键>\<会话ID>.jsonl` | **不按账号分目录，一直都在** |
| 侧边栏快照 | `<HOME>\.workbuddy\<uuid>\sidebar-list-snapshot.json` | 只是标题清单，不是数据源 |
| 用户级记忆 | `<HOME>\.workbuddy\user-<uuid>-personal\MEMORY.md` | 按账号分开，要手工复制 |
| 工作区记忆 | `<工作区>\.workbuddy\memory\` | 跨账号共享，通常不用管 |

工作区键是工作区路径把非字母数字替换成 `-` 得到的，例如 `E:\AI\workbuddy` → `e-AI-workbuddy`。找不到时直接 `projects` 下递归搜会话 ID 即可。

## 三条铁律（都是踩过的坑）

1. **读库必须用正常模式** `sqlite3.connect(db)`。不要用 `file:...?mode=ro` 的只读 URI 去判断"表里没数据"——WAL 文件里已提交的行，只读 URI 读不到，会得到"只有一张迁移记录表"的假象。判据：`sessions` 应该有几十上百行；如果是 0 行，先怀疑读法，别急着下结论说数据没了。

2. **正文在 `projects\*\*.jsonl`**。不要再去 `space-history`、`tasks`、`logs\<日期>\sdk\conversations`、`local_storage` 里找正文——那些只有索引、变更 diff、`contentLength` 和哈希。日志里的 `user_message_chunk` 只记了长度，不含文字。

3. **改完必须完全退出客户端再打开**。侧边栏列表存在渲染进程内存里，只改数据库不重启，界面不会有任何变化，容易误判成"迁移失败"。

## 流程

1. 建议先完全退出 WorkBuddy 客户端，避免写锁。
2. 体检：`python scripts/inspect.py` —— 看清这台机器上有哪几个账号、各自多少会话、正文在不在、定时任务归谁。
3. 认准 `--old`（旧账号）和 `--new`（当前要用的账号），写 UUID 前 8 位就够，脚本自己解析成全 UUID。
4. 演习：`python scripts/migrate.py --old a1b2c3d4 --new e5f6a7b8`，先看影响行数对不对。
5. 执行：加 `--apply`。会自动做一致快照备份到 `backups\`，然后在一个事务里改完并跑 `integrity_check`。
6. 重启客户端，核对侧边栏。
7. 需要正文原文时：`python scripts/scan_text.py 关键词 --export "<导出目录>"`，直接把对话导成 Markdown。

## 迁移具体改哪几行

| 目标 | SQL 语义 |
| --- | --- |
| `sessions.user_id` | 旧 → 新，只迁 `transport` 为 `local` 或空的 |
| `sessions.space_id` | 指向的 space 改到新账号已有的 space（`--spaces merge`，默认） |
| `spaces.user_id` | 整块 space 迁给新账号，保留原分组（`--spaces move`，可选） |
| `automations.owner_user_id` | 旧 → 新，**必须显式加 `--with-automations`**，默认跳过 |
| `automation_delivery_outbox.owner_user_id` | 同上，跟随 `--with-automations` |

要点：
- **默认不迁 `transport` 是 `cloud`/`teams` 的会话**。那是云端绑在旧账号下的，改本地归属没意义，还可能和云端对不上。确实要迁加 `--include-cloud`。
- **`automations` 默认不迁**，原因见下面"常见坑"第一条。只迁会话，先重启确认界面正常，再单独处理定时任务。
- `automations` 的正确恢复路径是**在客户端里重建**：用新账号建一条同样的任务（名称、提示词、频率照抄），确认跑通后再删旧的那条。这样 `owner`、模型、技能、权限模式都由平台自己写，比改库可靠。
- 脚本幂等，重复跑第二次影响 0 行。
- 会话正文一个字都不用搬。

## 什么情况下这套不管用

- **换了电脑 / 重装系统**：本地没有 `projects\*.jsonl`，云端会话只能切回旧账号登录让它同步下来。本地库迁移帮不上。
- **多设备同步**：本机改完，别的设备看到的还是旧归属。
- **组织 / 团队空间**：`conversation_origin` 不是 personal 的，归属由服务端控制，改本地无效。
- **旧账号在别处仍在使用**：改归属等于把本机这份数据划给新账号，云端那一份不动，两边会各看各的。

## 常见坑

- `database is locked`：客户端还在跑。先退干净；`BEGIN IMMEDIATE` 能立刻暴露锁冲突，比等到 commit 才发现好。
- 备份不要用 `copy`：正在跑的库直接复制会拿到撕裂文件。必须用 `con.backup(dst)` 做一致快照（含 WAL）。需要 SQLite ≥ 3.27，`inspect.py` 会打印版本。
- `deleted_at` 的 `null` 和 `-1` 都算"未删除"（`-1` 是已从列表移除但保留）。统计有效会话两个都要算，否则会少算一大截。
- 迁完界面还看不到：检查 `sessions.space_id` 指向的 space 是否已经属于新账号。侧边栏是按 space 分组的。
- 用户级 `MEMORY.md` 不跟数据走。需要的话手工把 `user-<旧>-personal\MEMORY.md` 复制到 `user-<新>-personal\MEMORY.md`（写文件用 `io.open(..., encoding='utf-8', newline='')`）。
- **判断定时任务活着没有，别只看 `status`**。软删的行 `status` 仍是 `ACTIVE`，但 `deleted_at` 非空；停摆的行 `next_run_at` 早于今天。换账号后旧 owner 的任务基本就这两种状态——界面看不见、也不会执行，都是无害的孤儿行。
- **不要为了"清理"孤儿行去直接改 `automations` 表**。定时任务有专门的接口，绕过去改容易状态不一致。客户端里看不到旧账号的任务，留着没有危害。
- **别靠改 owner 迁移任务**。改过来的任务如果和新建的重名，两条都被调度就会重复执行（比如日志清理跑两遍）。宁可重建一条新的，再删旧的。
- 别只看 `workbuddy.db` 就说"没有"：还有 `edge-sync-mapping-v4.db`，但前者才是会话所在。
- 回滚：关掉客户端，把 `backups\workbuddy-*.db` 覆盖回 `workbuddy.db`，同时删掉同目录的 `-wal`、`-shm`。

## 验证清单

- [ ] `inspect.py` 的 `sessions 总行数` 是正常量级，不是 0
- [ ] `integrity_check` 输出 `ok`
- [ ] 新账号会话数 = 原有 + 迁入
- [ ] 抽 20 条有效会话，正文 jsonl 都存在
- [ ] 定时任务按"重建 + 删旧"处理过，或已确认旧 owner 的条目都是软删/停摆的孤儿行
- [ ] 重启客户端后侧边栏能看到旧会话
- [ ] 备份文件在 `backups\` 下，路径已记录

## 脚本

- `scripts/inspect.py` — 只读体检。不加参数看全部账号概览（会话数、有效数、最近活跃、正文存在率、space、automations、账号目录）；`--user 前缀` 列出该账号全部会话并标注正文有无。
- `scripts/migrate.py` — 归属迁移。默认演习，`--apply` 才写库；自动备份、事务、`integrity_check`、抽样核对正文、提示重启。
- `scripts/scan_text.py` — 正文搜索与导出。按关键词扫 `projects\*\*.jsonl`，命中会剥离客户端注入的 system-reminder / identity_context，只留真实对话；`--export` 输出 Markdown，`--session` 可整条导出。
