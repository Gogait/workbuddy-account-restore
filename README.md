# workbuddy-account-restore

WorkBuddy 换账号后找回旧账号数据的工具：把本机会话的归属改到当前账号，顺带清点机器上到底有几个账号、按关键词把对话原文翻出来导出成 Markdown。

> 非官方工具。不涉及云端账号数据，只在本地做归属迁移；写库前自动做一致快照备份。

## 解决什么问题

WorkBuddy 的会话按 `user_id` 存在本机 SQLite 里（`~/.workbuddy/workbuddy.db` 的 `sessions` 表），而**对话正文存在 `~/.workbuddy/projects/<工作区键>/<会话ID>.jsonl`，不按账号分目录**。

换登录账号后，界面只是换了过滤条件：数据既没删也没上传，旧会话在侧边栏“消失”了，正文文件一个字都没动。把这些行的 `user_id` 改到当前账号，重启客户端，会话就全部回来。

这个工具还覆盖两个容易漏的点：**定时任务**（`automations` 表的 `owner_user_id` 常被忘掉，任务会挂着不跑）和**用户级记忆**（`user-<uuid>-personal/MEMORY.md` 不跟数据走）。

## 边界与安全

- 只改本机数据库的归属字段（`user_id` / `space_id` / `owner_user_id`），不碰任何正文文件
- 写库前用 SQLite 在线备份接口做一致快照（含 WAL），备份在 `backups/`
- 单个事务内完成，结束跑 `integrity_check`
- 默认只迁本地来源（`transport` 为 `local` 或空）的会话；`cloud`/`teams` 来源留在旧账号，避免和云端对不上
- 定时任务默认不迁：旧账号的任务多数已软删或停摆，硬改归属一旦和新建的重名就会重复执行；恢复方式是在客户端重建一条，再删旧的
- 默认演习（dry-run），加 `--apply` 才写库；脚本幂等，重复跑影响 0 行
- 所有操作只在本机，不上传任何数据

## 目录结构

```text
workbuddy-account-restore/
├── SKILL.md              # 给 AI 用的完整说明：数据地图、铁律、SQL 语义、坑、验证清单
├── 说明.txt              # 给人看的操作手册（纯文本）
└── scripts/
    ├── inspect.py        # 只读体检：账号、会话数、正文存在率、spaces、automations
    ├── migrate.py        # 归属迁移，默认演习
    └── scan_text.py      # 按关键词搜正文并导出 Markdown
```

## 快速开始

```bash
# 1. 先看这台机器上有几个账号、各自剩多少数据
python scripts/inspect.py

# 2. 列出某个账号的全部会话，标注正文在不在（UUID 写前 8 位即可）
python scripts/inspect.py --user a1b2c3d4

# 3. 演习，看会改多少行
python scripts/migrate.py --old a1b2c3d4 --new e5f6a7b8

# 4. 执行
python scripts/migrate.py --old a1b2c3d4 --new e5f6a7b8 --apply

# 5. 完全退出客户端再打开，侧边栏才会刷新

# 6. 只想翻旧对话原文
python scripts/scan_text.py 关键词 --export "导出目录"
```

细节、`--spaces` 和 `--include-cloud` 的取舍、坑位与验证清单都在 [SKILL.md](SKILL.md)。

## 三条最容易搞错的地方

1. **读库要用正常模式**。`sqlite3.connect(db)` 会连 WAL 一起读；用 `file:...?mode=ro` 的只读 URI 读不到 WAL 里已提交的行，会看到“只有一张迁移表”的假象，从而误判成数据已经丢了。
2. **正文在 `projects/*/*.jsonl`**。`space-history`、`tasks`、`logs/*/sdk/conversations`、`local_storage` 里都没有正文，只有索引、diff 和正文的哈希/长度。
3. **改完必须完全退出客户端**。侧边栏列表在渲染进程内存里，不重启界面毫无变化。

## 依赖

- Python 3.6+（仅标准库）
- SQLite 3.27+（`Connection.backup()` 需要；`inspect.py` 会打印版本）
- 不需要客户端在运行，但建议先退出以避免写锁

## 已知限制

- 换电脑或重装系统后只存在云端的会话，本地没有正文文件，只能切回旧账号登录同步，本工具帮不上
- 多设备同步场景下，本机改完别的设备看不到
- 组织/团队空间的会话归属由服务端控制，改本地无效
- WorkBuddy 版本升级若改了表结构，脚本里的列名会失效，需要看 `PRAGMA table_info` 校正

## 姊妹项目

Trae CN 的同类问题走的是完全不同的路子（加密库不能动，只能开第二个实例通过 CDP 读 DOM）：[trae-account-data-migration](https://github.com/Gogait/trae-account-data-migration)。

## License

MIT
