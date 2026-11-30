# 账号与数据库说明

> 本文件面向「要上手跑这个项目 / 要改里面的数据 / 要讲清楚为什么这么建表」的人。
> 所有账号、密码、行数、字段都是**从当前 `data/app.db` 实测 + 源码对照**得来的，不是凭记忆写的。
>
> - 表结构权威来源：`app/models/*.py`（24 张表）
> - 账号权威来源：`app/db/seed_content.py` 的 `NAMED_USERS` / `DEMO_PASSWORD`
> - 行数权威来源：`data/app.db` 实查（见 §五）

---

## 一、先搞清楚怎么登录

| 项目 | 值 |
|---|---|
| 前端入口 | <http://127.0.0.1:5173/login> |
| 后端端口 | 8010（**纯 API，没有页面**，访问 `/` 只会拿到 `code: "API_ONLY"` 的 JSON） |
| 登录字段 | `email` 字段，但**填邮箱或用户名都能登**（服务端 `_find_user` 两者都查、都小写化） |
| 统一密码 | `zhiyuan2026` |
| 会话 Cookie | `zsid`（签名后携带 `sid`，`sid` 落 `user_session` 表） |
| 后台入口 | <http://127.0.0.1:5173/admin>（非管理员账号进去会被守卫弹回） |

登录页本身会把密码显示出来——这不是疏漏，是演示版刻意做的：

```python
# app/api/auth.py → brand_payload()
"demo_password": seedtext.DEMO_PASSWORD,
```

`/api/bootstrap` 匿名也会返回 200，`brand.demo_password` 就挂在里面。**生产必须删掉这一行。**

> 注意：密码错时接口返回的是 **HTTP 200 + `ok:false`**，不是 401。
> 这是为了让登录页统一渲染错误条（"邮箱或密码不正确，还可尝试 N 次"），不要按 REST 直觉去改它。

---

## 二、账号总表

### 2.1 12 个具名账号（都在这儿，一个不多一个不少）

密码全部是 `zhiyuan2026`。「用量」= `quota_usage.used_bytes - trash_bytes`（展示口径，不含回收站）。

| id | 用户名 | 姓名 | 登录邮箱 | 用户组 | 状态 | 用量 | 占比 | 在演示里干什么 |
|---|---|---|---|---|---|---|---|---|
| 1 | `lin` | 林知远 | `lin@zhiyuan.dev` | — | active | 12.40 GiB | 62% | **前台主账号**，D1–D4 的当事人，328 个文件 / 96 篇笔记全挂他名下 |
| 2 | `chen` | 陈舒 | `chen.shu@team.dev` | 设计共建 | active | 12.40 GiB | 62% | 设计共建 编辑；作业投递箱 所有者；动态作者 |
| 3 | `zhou` | 周野 | `zhou.ye@team.dev` | 低额配额 | active | 19.00 GiB | **95%** | 设计共建 编辑；读书会 所有者；配额逼近上限的赭石色进度条 |
| 4 | `li` | 李潇 | `li.yang@team.dev` | 只读访客 | active | 3.20 GiB | 16% | 设计共建 Viewer；ACL 里连"下载"都被收窄掉的那位 |
| 5 | `wang` | 王砚 | `wang.yan@team.dev` | 设计共建 | active | 7.83 GiB | 39% | 侵权举报条目的上传者（`IP.3`） |
| 6 | `gao` | 高野 | `gao.ye@team.dev` | — | active | 7.35 GiB | 37% | 证件信息机审条目的上传者 |
| 7 | `wangxiao` | 王骁 | `wang.xiao@team.dev` | 低额配额 | active | 20.00 GiB | **100%** | 已满，上传暂停示例 |
| 8 | `suxu` | 苏叙 | `su.xu@team.dev` | — | **disabled** | 0.40 GiB | 2% | 整行灰的禁用账号示例（登录会直接报"该账号已被禁用"） |
| 9 | `u_4821` | 何舟 | `he.zhou@team.dev` | 低额配额 | active | 20.00 GiB | **100%** | 风险事件「配额超限已暂停上传」的靶子 |
| 10 | `admin` | 齐活林 | `admin@zhiyuan.dev` | — | active | 6.49 GiB | 33% | **后台超管**（`superadmin`），能看设置页、能导出审计 |
| 11 | `ops` | 运营小陈 | `ops@zhiyuan.dev` | 运营组 | active | 1.30 GiB | 7% | **组管理员**（`group_admin`），只能管「设计共建」组 |
| 12 | `auditor` | 审计老周 | `auditor@zhiyuan.dev` | 合规组 | active | 8.87 GiB | 44% | **只读审计员**（`readonly_auditor`），点审核按钮会 403 |

### 2.2 我要看某个效果，该用哪个号？

| 想看什么 | 用哪个账号 | 具体路径 |
|---|---|---|
| 首页 / 云空间 / 备忘录的正常形态 | `lin` | `/space`、`/drive`、`/notes` |
| 后台总览 KPI、风险事件、7 天柱状 | `admin` | `/admin` |
| 内容审核队列（8 侵权 / 5 举报 / 3 机审 / 1 申诉） | `admin` 或 `ops` | `/admin/review` |
| 审计日志 + 哈希链校验 | `admin` | `/admin/audit` |
| **系统设置页**（只有超管能进） | `admin` | `/admin/settings` |
| 组管理员**看不到**系统设置 | `ops` | `/admin/settings` → 渲染"无权限"面板 |
| **只读审计员点不动按钮** | `auditor` | `/admin/review` → 按钮禁用 |
| 配额 95% 的赭石色进度条 | `zhou` | `/admin/users` 里看那一行 |
| 配额 100% + 上传暂停 | `wangxiao`、`u_4821` | 上传任意文件会被拒 |
| 禁用账号整行灰 | `suxu` | `/admin/users` 列表 |
| 共享空间成员角色差异 | `lin`（Owner）vs `li`（Viewer） | `/spaces/1` |

### 2.3 另外 24 个分页补充账号

不是为了让人登录用的，是为了让后台「用户与配额」列表**有第 2 页**。

| 项目 | 规则 |
|---|---|
| 用户名 | `u_1000` … `u_1023`（id 13–36） |
| 邮箱 | `{username}@team.dev` |
| 密码 | 同样是 `zhiyuan2026` |
| 姓名 | 从 12 个姓 × 12 个名里轮转生成（赵明、钱晨…） |
| 用户组 | 从 `None` / `设计共建` / `只读访客` / `低额配额` 里随机 |
| 用量 | 随机 5%–45%，回收站随机 0–60 MB |

所以**每个账号的密码都是 `zhiyuan2026`**，36 个全一样，包括 `u_1017` 这种你随手编的。

### 2.4 后台身份与能力矩阵

`admin_user` 表只有 3 行，都是**复用前台账号**做认证，不另存密码：

| 后台 id | 关联前台账号 | 角色 | 组 | 能力 |
|---|---|---|---|---|
| 1 | `admin`（齐活林） | `superadmin` 超级管理员 | — | `admin:view` `users:view` `users:write` `review:view` `review:decide` `audit:view` `audit:export` `audit:verify` `settings:view` |
| 2 | `ops`（运营小陈） | `group_admin` 组管理员 | 设计共建 | 除 `audit:export` `settings:view` 外全部 |
| 3 | `auditor`（审计老周） | `readonly_auditor` 只读审计员 | 合规组 | `admin:view` `users:view` `review:view` `audit:view` `audit:verify`（**无任何写能力**） |

能力常量在 `app/services/permission.py` 的 `ADMIN_CAPS`，前端只能靠
`bootstrap.admin.caps` 决定按钮显不显示，**真正的拦截在后端 `assert_admin()`**——改前端没用。

### 2.5 唯一一个禁用账号

`suxu` / 苏叙，`user.status = 'disabled'`。
登录时不是"密码错"，而是走另一条分支：

```python
ERROR_DISABLED = "该账号已被禁用，请联系管理员"
```

这条文案在 `app/services/auth.py`，改文案改这里。

---

## 三、密码是怎么存的

### 3.1 算法

argon2id，参数取 `argon2-cffi` 默认档（当前库里是 `m=65536,t=3,p=4`）：

```python
# app/security.py
def hash_password(raw: str) -> str:
    return _hasher.hash(raw)          # → $argon2id$v=19$m=65536,t=3,p=4$...

def verify_password(raw: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, raw)
    except (VerifyMismatchError, InvalidHashError, ValueError):
        return False                  # 哈希损坏返回 False，不抛异常
```

哈希**不可逆**，所以本文档没法列出"哈希原文"，只能告诉你原文是 `zhiyuan2026`。
想验证：随便挑个账号登一次，或者看 `tests/test_auth.py` 里就是这么用的。

### 3.2 一个要如实说的实现细节

种子只 **哈希一次**，然后 36 行全部复用同一个字符串：

```python
# app/db/seed.py → _seed_users()
password_hash = hash_password(C.DEMO_PASSWORD)   # 只算一次
for ... :
    user = User(..., password_hash=password_hash, ...)
```

后果：**36 个账号的 `password_hash` 完全一样**。实测验证：

```bash
python -c "
import sqlite3; c=sqlite3.connect('data/app.db')
rows=c.execute('select count(*), count(distinct password_hash) from user').fetchone()
print('总账号', rows[0], '不同哈希', rows[1])
"
# 输出：总账号 36 不同哈希 1
```

- 对演示：无所谓，还省了 36 次 argon2 计算（每次 ~50ms，能明显拖慢首次启动）。
- 对生产：等于把"撞库一次 = 全站沦陷"写进了架构。真实系统必须**每个用户独立 salt**（argon2 的 `hash()` 本身每次调用就带随机 salt，所以"一人一次调用"就自动解决了）。

### 3.3 怎么改密码

没有改密接口。要么改种子密码重灌，要么直接改库：

```bash
# 1) 算出新哈希
cd D:/project/vs/personal-space
uv run python -c "from app.security import hash_password; print(hash_password('新密码'))"

# 2) 写回（sqlite3 CLI）
sqlite3 data/app.db "UPDATE user SET password_hash='<上面输出的整串>' WHERE username='lin';"
```

改完**必须删掉旧会话**，否则已登录的浏览器还能继续用（Cookie 里的 `sid` 仍有效）：

```sql
DELETE FROM user_session;                 -- 或者在页面里点退出
```

> `user_session` 是"踢下线"的实现基础：删行 = 立刻失效。
> 单纯改 `SECRET_KEY` 也能让所有签名 Cookie 失效，但那是核弹，会连主题 Cookie 一起废掉。

### 3.4 上线前必须改的清单

| # | 事项 | 改哪里 |
|---|---|---|
| 1 | 删掉登录页的明示密码 | `app/api/auth.py` 的 `brand_payload()` 里 `demo_password` 那一行 |
| 2 | 每个用户独立哈希一次 | `app/db/seed.py` → `_seed_users()` 把 `hash_password` 移进循环 |
| 3 | 换 `SECRET_KEY` | `.env` 的 `PS_SECRET_KEY` |
| 4 | 开 `COOKIE_SECURE` | `.env` 的 `PS_COOKIE_SECURE=true`（必须先上 HTTPS） |
| 5 | 提取码改哈希存储 | `share_link.access_code` 现在是明文，见 §四 |
| 6 | 关演示时钟 | `.env` 的 `PS_DEMO_MODE=false` |
| 7 | 关演示种子 | `.env` 的 `PS_SEED_DEMO_DATA=false`（否则 36 个演示账号与 12.4 GiB 假占用会进正式库；`/healthz` 的 `seed` 会变成 `"disabled"`） |
| 8 | 用环境变量引导首个超管 | 空库首启时设 `PS_BOOTSTRAP_ADMIN_EMAIL` + `PS_BOOTSTRAP_ADMIN_PASSWORD`（≥8 位）。启动即建 `User`（20 GiB）+ `QuotaUsage` + `AdminUser(superadmin)`，并写一条 `SYSTEM` 审计；之后就能用它登录后台，用「用户与配额 → 新建用户」开出真实账号。**建好后立刻删掉这两个变量并重启、改密** |

> **第 8 条为什么必须用环境变量**：空库里 `user` / `admin_user` 都是 0 行，而
> `POST /api/admin/users` 需要已登录的管理员 —— 没有引导就没有任何入口。
> 规则是**只在 `admin_user` 表为空时生效一次**（幂等，重启不会重复建）；
> 两个变量只配一个、或密码不足 8 位时只打 ERROR 且服务照常启动（但无管理员）。
>
> 备选做法（环境变量用不了时，例如无法改部署配置）：
> ① 临时以 `PS_SEED_DEMO_DATA=true` 起一次，用种子里的 `admin` 建好正式账号后，
> 再以 `false` 重启并手工清掉 36 个演示账号；
> ② 直接用 `sqlite3` 往 `user` + `quota_usage` + `admin_user` 三张表各插一行
> （密码哈希见 §3.3 的 `hash_password` 命令）。两者都容易漏表、漏账本行，
> 所以只作为兜底。

---

## 四、演示用的其他"凭证"

### 4.1 分享链接与提取码

`share_link` 表 8 行，访问路径 `/s/{code}`：

| 链接码 | 标题 | 模式 | 提取码 | 状态 | 备注 |
|---|---|---|---|---|---|
| `design-a7f3` | 设计共建 · 只读分享 | preview | **4826** | active | 主演示链接，7 天后到期 |
| `hw-3k9d` | 作业投递箱 | upload | 无 | active | 永久有效，只给上传不给看 |
| `design-k2m8` | 读书会 · 书摘下载 | download | **7391** | active | 30 天有效 |
| `read-q4w7` | 读书会 · 书摘预览 | preview | 无 | active | 永久有效 |
| `job-p8t2` | 2026 校招 · 简历投递 | upload | **5162** | **disabled** | 手动停用示例 |
| `design-b5n1` | 校招旧通道 · 停止使用 | download | 无 | **disabled** | 手动停用示例 |
| `read-c3v9` | 三月共读 · 已结束 | preview | **2048** | **expired** | 2026-10-15 已过期（早于演示日 10-18） |
| `hw-r6y4` | 补交作业通道 | upload | 无 | active | 2026-11-01 到期 |

`access_code` 是**明文存储**的（`String(12)`）。演示版为了让"输入 4826 就能进"可复现，没做哈希。
生产改成 `access_code_hash` + 常数时间比较，别照抄。

### 4.2 空间角色

`space_member` 16 行，4 个空间：

| 空间 | 所有者 | 成员数 | 谁在里面 |
|---|---|---|---|
| 1 设计共建 | `lin` | 7 | lin(owner)、chen(editor)、zhou(editor)、li(viewer) + 3 个影子成员 |
| 2 作业投递箱 | `chen` | 3 | chen(owner)、wang(editor)、gao(viewer) |
| 3 读书会 | `zhou` | 4 | zhou(owner)、chen(editor)、li(viewer)、gao(viewer) |
| 4 2026 校招 | `lin` | 2 | lin(owner)、zhou(admin) |

「影子成员」= `is_shadow=1`，指向前台普通账号但没有真实协作行为。目的是让头像组能显示
"7 人"（5 个可点 + 2 个影子）——**不造影子成员就凑不出设计稿上的人数**。

---

## 五、数据库总览

| 项目 | 值 |
|---|---|
| 引擎 | SQLite（`aiosqlite` 异步驱动） |
| 文件 | `data/app.db`（+ `app.db-wal` / `app.db-shm`） |
| 大小 | 约 1.0 MB |
| 表数 | **23** |
| 建表方式 | `Base.metadata.create_all`（**无 Alembic 迁移**，改字段 = 删库重建） |
| 连接串 | `PS_DB_URL`，默认 `sqlite+aiosqlite:///<项目>/data/app.db` |
| 时间存储 | 全部 **naive UTC**，展示统一转 UTC+8（`app/db/base.py`） |

### 24 张表按业务域分组

| 域 | 表 | 张数 |
|---|---|---|
| 账号 | `user` `user_session` `login_log` | 3 |
| 空间 | `space` `space_member` `space_invite` `permission` | 4 |
| 文件 | `file_node` `quota_usage` | 2 |
| 内容 | `notebook` `note` `tag` `note_tag` `todo` | 5 |
| 分享 | `share_link` | 1 |
| 后台合规 | `admin_user` `audit_log` `review_item` `user_risk_stat` | 4 |
| 运营 | `activity_log` `stat_snapshot` `risk_event` `outbox` `app_meta` | 5 |

### 当前行数（实测当前 `data/app.db`）

| 表 | 行数 | 种子基线 | 说明 |
|---|---|---|---|
| `user` | 36 | 36 | 12 具名 + 24 补充 |
| `user_session` | 4 | 0 | 你本地登录过几次就几条 |
| `login_log` | 44 | 40 | 多出来的是本地真实登录 |
| `space` | 4 | 4 | |
| `space_member` | 16 | 16 | |
| `space_invite` | 0 | 0 | 邀请链接：种子为空，由 owner 在界面上现生成 |
| `permission` | 4 | 4 | 只收窄，不授予 |
| `file_node` | 380 | 380 | 328 个人未删 + 12 回收站 + 40 空间 |
| `quota_usage` | 40 | 40 | 36 用户 + 4 空间 |
| `notebook` | 4 | 4 | 工作 / 读书 / 生活 / 灵感 |
| `note` | 96 | 96 | 44 工作 + 28 读书 + 24 生活 |
| `tag` | 6 | 6 | |
| `note_tag` | 131 | — | 多对多，按规则生成 |
| `todo` | 4 | 4 | 3 条已完成 |
| `share_link` | 8 | 8 | |
| `admin_user` | 3 | 3 | |
| `audit_log` | 1284 | 1284 | 1276 生成 + 8 逐字，SHA-256 链 |
| `review_item` | 17 | 17 | 8 ip / 5 report / 3 machine / 1 appeal |
| `user_risk_stat` | 12 | 12 | 上传者 90 天历史 |
| `activity_log` | 44 | 44 | 3 条逐字 + 41 生成 |
| `stat_snapshot` | 26 | 26 | 键值结构 |
| `risk_event` | 3 | 3 | 高 / 中 / 低各一 |
| `outbox` | 3 | 3 | 2 email + 1 sms，全部 queued |
| `app_meta` | 3 | 3 | `seed_version=v2`、`demo_anchor`、`seeded_at` |

> 启动时会自检：任何一张核心表的行数、12.4 GiB 容量、哈希链完整性不成立，**直接抛错不让启动**
> （`app/db/seed.py` 的 `_assert_integrity()`）。所以行数不是"大概"，是启动门槛。

---

## 六、逐表字段说明

字段类型来自 `app/models/*.py` 的 `mapped_column`，注释里写的是"为什么要这个字段"。

### 6.1 账号域

#### `user` — 前台账号主体

| 字段 | 类型 | 约束 | 作用 / 为什么 |
|---|---|---|---|
| `id` | Integer | PK, 自增 | |
| `username` | String(32) | NOT NULL, **UNIQUE** | 登录可以填它；同时是 ACL 里 `subject_key` 的取值 |
| `email` | String(160) | NOT NULL, **UNIQUE** | 主登录名 |
| `password_hash` | String(255) | NOT NULL | argon2id 整串（含 salt 与参数） |
| `display_name` | String(64) | NOT NULL | 界面显示名，头像取首字 |
| `avatar_color` | String(7) | NOT NULL, 默认 `#14161A` | 8 个设计令牌色轮转，避免头像全黑 |
| `quota_bytes` | BigInteger | NOT NULL, 默认 20 GiB | **账号维度的配额上限** |
| `group_name` | String(64) | NULL | 只是标签（"设计共建""低额配额"），**不参与任何配额计算** |
| `status` | String(16) | NOT NULL, index | `active` / `disabled`，登录时判定 |
| `theme` | String(8) | NOT NULL, 默认 light | 用户偏好，和 Cookie 里的 `zs_theme` 互为兜底 |
| `last_login_at` | DateTime | NULL | 后台"最后登录"列 |
| `created_at` / `updated_at` | DateTime | NOT NULL | `TimestampMixin`，默认值走 `app_time()` |

> 为什么 `quota_bytes` 和 `quota_usage.capacity_bytes` 存了两份？
> 前者是"承诺给多少"，后者是"这一轮对账时按多少算"。真实系统里套餐变更会让两者短暂不一致，
> 拆开才能在变更时保留审计痕迹。

#### `user_session` — 会话

| 字段 | 类型 | 约束 | 作用 / 为什么 |
|---|---|---|---|
| `id` | String(48) | PK | 32 字符随机串（`secrets.token_urlsafe(24)`），**不是自增**，防猜 |
| `user_id` | Integer | FK→`user.id` ON DELETE CASCADE, index | 删用户自动踢下线 |
| `remember` | Boolean | NOT NULL | 是否勾了"记住我"（决定 7 天还是 30 天） |
| `expires_at` | DateTime | NOT NULL | 过期判定用 `app_time()`，和签发同一个时钟 |
| `revoked_at` | DateTime | NULL | 非空 = 已踢下线/已登出 |
| `ip` / `user_agent` | String | NULL | 新设备登录校验的依据 |

> **为什么会话要落库而不是纯签名 Cookie**：纯 JWT 做不到"立刻踢下线"。
> 这里 Cookie 只带一个签名的 `sid`，真伪靠签名、有效性靠这张表——签名对但表里没行照样拒绝。

#### `login_log` — 登录尝试

| 字段 | 类型 | 约束 | 作用 / 为什么 |
|---|---|---|---|
| `id` | Integer | PK | |
| `user_id` | Integer | FK→`user.id` ON DELETE **SET NULL** | 账号被删也要留痕，所以是 SET NULL 不是 CASCADE |
| `email_input` | String(160) | NOT NULL | **用户输入的原文**，注意可能是不存在的邮箱 |
| `success` | Boolean | NOT NULL | |
| `ip` / `user_agent` | String | NULL | |
| `created_at` | DateTime | NOT NULL | |
| 复合索引 | — | (`email_input`, `created_at`) | 失败计数查的就是"某邮箱近 15 分钟失败次数" |

> 为什么用 `email_input` 而不是 `user_id` 做失败计数键：**撞库的人会填不存在的邮箱**，
> 按 `user_id` 统计等于对最该拦的那批流量完全失明。

### 6.2 空间域

#### `space` — 共享空间

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `name` | String(64) | NOT NULL | |
| `description` | Text | NULL | 空间简介 |
| `owner_id` | Integer | FK→`user.id` ON DELETE **RESTRICT** | **有空间就不能删人**，防止空间变孤儿 |
| `quota_bytes` | BigInteger | NOT NULL | 空间配额（设计共建 50 GiB） |
| `used_bytes` | BigInteger | NOT NULL | 冗余字段，和 `quota_usage` 双写 |
| `member_count` | Integer | NOT NULL | 冗余字段，成员增删时回填；头像组要读它 |
| `status` | String(16) | NOT NULL | `active` / `archived` |

> `used_bytes` / `member_count` 是**故意的反范式**：空间列表页一次要渲染 4 个空间，
> 每个都去 `SUM(file_node.size)` + `COUNT(space_member)` 就是 8 次聚合查询。
> 演示数据量小看不出差别，但这个取舍要能讲清楚。

#### `space_member` — 成员与角色

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `space_id` | Integer | FK→`space.id` ON DELETE CASCADE | |
| `user_id` | Integer | FK→`user.id` ON DELETE CASCADE | |
| `role` | String(16) | NOT NULL | `owner` / `admin` / `editor` / `viewer` |
| `is_shadow` | Boolean | NOT NULL, 默认 false | 影子成员：凑人数但不可点、无真实行为 |
| `invited_by` | Integer | NULL | 邀请人（**故意不建 FK**，邀请人删了不该让成员关系崩） |
| `joined_at` | DateTime | NOT NULL | 成员表"加入时间"列 |
| 唯一约束 | — | (`space_id`, `user_id`) | 同一人不能在同一空间有两个角色 |

#### `space_invite` — 邀请链接

> 与 `share_link` 的分工：`share_link` 让**匿名访客**访问**内容**；`space_invite` 让**登录用户**获得**成员身份**。

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `code` | String(32) | UNIQUE | 10 位码，字符集 `abcdefghijkmnpqrstuvwxyz23456789`（去掉易混的 `0 o 1 l`） |
| `space_id` | Integer | FK→`space.id` CASCADE | 加入哪个空间 |
| `role` | String(16) | NOT NULL, 默认 `editor` | 加入后的角色：`viewer` / `editor` / `admin`（**不含 owner**） |
| `created_by` | Integer | FK→`user.id` SET NULL, NULL | 邀请人；人删了链接留给空间 |
| `expires_at` | DateTime | NULL | 空 = 永久有效 |
| `max_uses` | Integer | NULL | 空 = 不限次数 |
| `used_count` | Integer | NOT NULL, 默认 0 | 已接受次数 |
| `status` | String(12) | NOT NULL, 默认 `active` | 只存 `active` / `disabled`；`expired` / `exhausted` 是**推导**出来的 |
| `last_used_at` | DateTime | NULL | 最后一次被接受的时间 |
| 索引 | — | (`space_id`, `status`) | 列表页按空间+状态查 |

**状态推导**（`services/invite.state_of`）优先级：`disabled` > `expired` > `exhausted` > `active`。
次数用尽**不写库**——否则放宽 `max_uses` 后链接不会自动复活，得手工改状态。

#### `permission` — ACL（只收窄）

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `space_id` | Integer | FK→`space.id` CASCADE | |
| `node_id` | Integer | FK→`file_node.id` CASCADE, NULL | 空 = 空间级；非空 = 单文件级 |
| `subject_type` | String(8) | NOT NULL | `role` 或 `user` |
| `subject_key` | String(32) | NOT NULL | 角色名（`viewer`）或用户名（`li`） |
| `actions` | Integer | NOT NULL | **位掩码**：1 查看 / 2 下载 / 4 上传 / 8 编辑 / 16 删除 / 32 管成员 / 64 管空间 / 128 转分享 |
| `created_at` | DateTime | NOT NULL | |

**位掩码是这套 ACL 的核心**。角色先给一个基础掩码，ACL 只能做**与运算收窄**：

```python
ROLE_MASK = {"owner": 255, "admin": 191, "editor": 159, "viewer": 3}
effective = role_mask & acl_mask      # 永远 ≤ role_mask，不可能越权
```

4 条实测数据正好演示了这条规则：

| space_id | subject | actions | 效果 |
|---|---|---|---|
| 1 | role `viewer` | 3 | 只看+下载（1\|2），原本 viewer 就是 3，等于没变 |
| 1 | user `li` | 1 | 李潇**连下载都没了**（3 & 1 = 1） |
| 2 | role `viewer` | 1 | 投递箱 viewer 只能看 |
| 3 | role `viewer` | 3 | 读书会 viewer 正常 |

> 为什么不做"授予"：一旦允许 ACL 授予，就得处理"谁能授予、授予的上限是多少"的无限递归。
> 只允许收窄，权限模型就是单调递减的，可以一眼看出某人的最终权限不可能超过他的角色。

### 6.3 文件域

#### `file_node` — 文件/文件夹统一节点（全库最核心的表）

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `owner_type` | String(8) | NOT NULL | `user` 或 `space` |
| `owner_id` | Integer | NOT NULL | 配合上字段定位归属，**不建 FK**（一个字段指向两张表，SQLite 做不到） |
| `parent_id` | Integer | FK→**自身** `file_node.id` CASCADE, NULL | 空 = 根目录；**自引用**表达树 |
| `is_dir` | Boolean | NOT NULL | 文件夹/文件二态 |
| `name` | String(255) | NOT NULL | 不含路径，路径由 `parent_id` 链还原 |
| `mime` | String(128) | NOT NULL | 目录固定 `inode/directory` |
| `size` | BigInteger | NOT NULL | 字节；目录固定 0 |
| `sha256` | CHAR(64) | NULL | 内容指纹，秒传/去重依据 |
| `storage_key` | String(255) | NULL | 物理存储相对路径；种子生成的假文件这里是 NULL |
| `thumb_key` | String(255) | NULL | 缩略图键；非空才能渲染真 `<img>` |
| `image_w` / `image_h` | Integer | NULL | 图片原始尺寸，抽屉里显示"2400×1600" |
| `is_shared` | Boolean | NOT NULL | 是否已共享（列表"状态"列） |
| `shared_label` | String(64) | NULL | 抽屉里的"设计共建 · 5 人" |
| `deleted_at` | DateTime | NULL, index | **非空 = 在回收站**，软删除 |
| `deleted_from` | String(255) | NULL | "云空间 / 备份"，回收站显示来源 |
| `created_by` | Integer | FK→`user.id` SET NULL | |
| `created_at` / `updated_at` | DateTime | NOT NULL | |
| 索引 1 | — | (`owner_type`,`owner_id`,`parent_id`,`deleted_at`) | 列表页主查询：某人的某目录下未删节点 |
| 索引 2 | — | (`owner_type`,`owner_id`,`sha256`) | 秒传查重 |

**为什么一张表装三种空间（我的空间 / 共享空间 / 回收站）**：

- 回收站不是独立表 → 靠 `deleted_at IS NOT NULL` 表达，恢复 = 把它置 NULL，不用搬数据。
- 共享空间不是独立表 → 靠 `owner_type='space'` 表达，同一套列表/上传/移动/删除代码全部复用。
- 拆成三张表的话，每个功能都要写三遍，且"从我的空间移动到共享空间"要跨表搬行 + 改一堆 FK。

代价：`owner_type` 无法建 FK 约束，只能在应用层保证合法（`OWNER_TYPES = ("user","space")` 常量兜底）。
这是有意用**数据库约束换代码复用**。

#### `quota_usage` — 配额账本

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `owner_type` / `owner_id` | String(8) / Integer | UNIQUE 组合 | 用户和空间共用一张账本 |
| `used_bytes` | BigInteger | NOT NULL | **含回收站**（配额判定口径） |
| `trash_bytes` | BigInteger | NOT NULL | 回收站体积，单独记账 |
| `file_count` / `folder_count` | Integer | NOT NULL | 展示用计数 |
| `capacity_bytes` | BigInteger | NOT NULL | 本轮对账容量 |
| `reconciled_at` | DateTime | NOT NULL | 上次对账时间 |
| 唯一约束 | — | (`owner_type`,`owner_id`) | 一个主体只有一行账本 |

**这是全项目最容易讲错的一张表**，两个口径必须分清：

```
配额判定（能不能再传）：used_bytes                       ← 回收站也占额度，不然"删了就等于免费"
界面展示（进度条）：   used_bytes - trash_bytes           ← 用户眼里"我删了，空间该还给我"
```

实测 `lin`：`used_bytes = 15,246,740,275`（14.2 GiB），`trash_bytes = 1,932,735,283`（1.8 GiB），
展示 = 13,314,004,992 = **12.40 GiB = 62%**。

`app/services/quota.py` 的 `view_of()` 负责这个减法，**别在别处再算一遍**。

### 6.4 内容域

#### `notebook` — 笔记分类

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `user_id` | Integer | FK→`user.id` CASCADE, index | **每个用户自己的分类**，不是全局分类 |
| `name` | String(32) | NOT NULL | 工作 / 读书 / 生活 / 灵感 |
| `sort_order` | Integer | NOT NULL | 侧栏顺序，用户拖拽后写这里 |

#### `note` — 笔记主体

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `user_id` | Integer | FK→`user.id` CASCADE, index | |
| `notebook_id` | Integer | FK→`notebook.id` **SET NULL** | 分类删了笔记不能跟着没 |
| `title` | String(200) | NOT NULL | |
| `content_md` | Text | NOT NULL | **只存 Markdown 源**，HTML 每次渲染现生成 |
| `excerpt` | String(300) | NOT NULL | 列表两行摘要，写时算好 |
| `word_count` | Integer | NOT NULL | 字数，**口径必须和 `notesvc.word_count()` 一致** |
| `deleted_at` | DateTime | NULL | 笔记也有回收站 |
| `created_at` / `updated_at` | DateTime | NOT NULL | |
| 索引 | — | (`user_id`,`deleted_at`,`updated_at`) | 列表按更新时间倒序 |

> 为什么 `content_md` 只存 Markdown：渲染后的 HTML 体积是源文的 3–5 倍，
> 且一旦模板改版，存量 HTML 就和新样式不一致。存源文 = 样式永远单一真相。

#### `tag` — 标签

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `user_id` | Integer | FK→`user.id` CASCADE, index | |
| `name` | String(32) | NOT NULL | |
| 唯一约束 | — | (`user_id`, `name`) | **每用户独立命名空间**：你的"工作"和我的"工作"是两个标签 |

#### `note_tag` — 多对多

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `note_id` | Integer | FK→`note.id` CASCADE, **PK 之一** | |
| `tag_id` | Integer | FK→`tag.id` CASCADE, **PK 之一** | |

复合主键 = 天然防重复关联，不需要额外唯一索引。131 行关联支撑 96 篇笔记。

#### `todo` — 首页今日待办

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `user_id` | Integer | FK→`user.id` CASCADE, index | |
| `title` | String(200) | NOT NULL | |
| `done` | Boolean | NOT NULL, index | 侧栏"3/4 已完成"靠它 |
| `sort_order` | Integer | NOT NULL | |
| `due_date` | DateTime | NULL | |
| `completed_at` | DateTime | NULL | `done` 为真时填；不填就无法算"什么时候完成的" |

### 6.5 分享域

#### `share_link` — 对外分享链接

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `code` | String(32) | NOT NULL, **UNIQUE** | URL 里的 `/s/design-a7f3`，对外唯一标识 |
| `title` | String(120) | NOT NULL | 分享页标题 |
| `space_id` | Integer | FK→`space.id` CASCADE, index, NULL | 分享整个空间 |
| `node_id` | Integer | FK→`file_node.id` CASCADE, NULL | 或只分享单个文件；两者至少一个非空 |
| `created_by` | Integer | FK→`user.id` SET NULL | 创建人删了，链接还得能用 |
| `mode` | String(12) | NOT NULL | `preview` 仅预览 / `download` 可下载 / `upload` 仅投递 |
| `need_code` | Boolean | NOT NULL | 是否需要提取码 |
| `access_code` | String(12) | NULL | 提取码，**明文**（生产必须改哈希） |
| `expires_at` | DateTime | NULL | 空 = 永久；过期由服务层按 `app_time()` 判定后回写 `status` |
| `max_downloads` | Integer | NULL | 空 = 不限 |
| `download_count` | Integer | NOT NULL | 计数器 |
| `access_count` | Integer | NOT NULL | 访问计数 |
| `status` | String(12) | NOT NULL, index | `active` / `disabled` / `expired` 三态 |
| `last_access_at` | DateTime | NULL | "最近访问"列 |

> `status` 里同时存在 `expired` 和 `expires_at` 是**冗余但必要**：
> 前者能进索引用于列表筛选，后者是精确时刻。只靠 `expires_at < now` 筛选，索引设计会很难看。

### 6.6 后台合规域

#### `admin_user` — 后台身份

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `user_id` | Integer | FK→`user.id` CASCADE, **UNIQUE** | 一个前台账号最多一个后台身份 |
| `role` | String(20) | NOT NULL | `superadmin` / `group_admin` / `readonly_auditor` |
| `group_name` | String(64) | NULL | 组管理员管哪个组 |
| `last_login_at` | DateTime | NULL | |
| `created_at` | DateTime | NOT NULL | |

> **为什么不给后台单独建账号表**：那样同一个人要记两套密码，且"前台的齐活林"和"后台的齐活林"
> 会变成两个 id，审计日志里对不上人。拆成 `user`（认证）+ `admin_user`（授权）两层是最省的。

#### `audit_log` — 仅追加审计日志（哈希链）

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | 物理行号 |
| `seq` | Integer | NOT NULL, **UNIQUE** | 逻辑序号，从 1 递增，**链的顺序** |
| `actor_id` | Integer | NULL | 操作人；SYSTEM 为 NULL（**故意不建 FK**：人删了审计记录必须留下） |
| `actor_name` | String(64) | NOT NULL | 冗余存名字，人就删了也能看懂是谁干的 |
| `actor_role` | String(24) | NOT NULL | 当时的角色快照 |
| `action` | String(48) | NOT NULL, index | `REVIEW_APPROVE` 等 |
| `target_type` / `target_id` | String(24) / Integer | | 操作对象 |
| `target_label` | String(200) | NULL | 对象名称快照 |
| `status_before` / `status_after` | String(32) | NULL | 状态迁移，一眼看出改了什么 |
| `reason_code` | String(16) | NULL, index | `IP.3` / `QUOTA.9` 等理由码 |
| `before_json` / `after_json` | Text | NULL | 完整前后快照（确定性 JSON：`sort_keys=True`） |
| `prev_hash` | CHAR(64) | NOT NULL | **上一条的 hash**，seq=1 时全 0 |
| `hash` | CHAR(64) | NOT NULL | `SHA256(规范化字段 + prev_hash)` |
| `created_at` | DateTime | NOT NULL, index | |

**哈希链为什么能防篡改**：改任何一条的 `action`，它的 `hash` 就变；下一条的 `prev_hash` 对不上，
校验立刻定位到断点。想改一条必须重算后面全部并让 `seq` 连续——而 `seq` 有唯一约束。

校验入口：`app/services/audit.py` 的 `verify_chain()`，后台 `/admin/audit` 页面就能点。
启动自检也会跑一遍（`_assert_integrity()`），链断了服务起不来。

> `before_json` / `after_json` 必须是**确定性序列化**（`dump_json` 里 `sort_keys=True`）。
> 否则同内容不同键序会算出不同 hash，链自己就断了。

#### `review_item` — 审核条目

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `queue` | String(12) | NOT NULL | `ip` 侵权 / `report` 举报 / `machine` 机审 / `appeal` 外链体检 |
| `file_name` | String(200) | NOT NULL | |
| `mime` | String(128) | NULL | |
| `size_bytes` | Integer | NULL | |
| `owner_label` | String(64) | NOT NULL | 文件所属空间/人（展示用文案） |
| `uploader_id` | Integer | FK→`user.id` SET NULL | 可点进用户页 |
| `uploader_label` | String(64) | NOT NULL | 上传者名快照 |
| `signals` | Text | NOT NULL | **JSON 数组字符串**：命中的信号列表 |
| `risk_score` | Float | NULL | 0–1 风险分 |
| `source` | String(120) | NULL | 举报来源/检测引擎 |
| `content_excerpt` | Text | NOT NULL | 内容摘录（**媒体本身不外链**） |
| `wait_started_at` | DateTime | NOT NULL | 进队时刻，SLA 倒计时起点 |
| `status` | String(16) | NOT NULL | `pending` / `approved` / `restricted` / `removed` / `escalated` |
| `reason_code` | String(16) | NULL | 处理理由码 |
| `note` | String(500) | NULL | 处理备注 |
| `decided_by` / `decided_at` | Integer / DateTime | NULL | 谁、什么时候处理的 |
| `hide_media` | Boolean | NOT NULL, 默认 true | 审核页默认模糊媒体（怕审的人自己先违规） |
| 索引 1 | — | (`queue`,`status`) | 队列表主查询 |
| 索引 2 | — | (`status`,`wait_started_at`) | 算等待时长/SLA 风险 |

> `signals` 存 JSON 而不是建 `review_signal` 子表：信号是纯展示用的短数组（2–4 个字符串），
> 没有单独查询需求。拆表只会让列表页多一次 join。这是**明确知道边界才做的反范式**。

#### `user_risk_stat` — 上传者 90 天历史

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `user_id` | Integer | FK→`user.id` CASCADE, **PK** | 一人一行，主键即外键 |
| `warnings` | Integer | NOT NULL | 90 天警告数 |
| `removed` | Integer | NOT NULL | 90 天被删内容数 |
| `appeal_revoke_rate` | Float | NOT NULL | 申诉撤销率 0–1 |
| `history_note` | String(120) | NULL | 一句话画像 |
| `updated_at` | DateTime | NOT NULL | 快照时间 |

> 为什么不实时算：这 3 个指标要扫 `audit_log` 全表 + 时间窗口聚合，
> 审核页每次打开都算一遍会让 SLA 倒计时卡住。用快照表 + 定时刷新是标准做法。

### 6.7 运营域

#### `activity_log` — 活动流

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `space_id` | Integer | NULL, index | 空 = 个人动态 |
| `actor_id` | Integer | NULL | 操作人 id |
| `actor_name` | String(64) | NOT NULL | **冗余存名字**，否则每次渲染都要 join user |
| `action` | String(48) | NOT NULL | `FILE_UPLOAD` / `NOTE_UPDATE` / `COMMENT_ADDED` 等 11 种 |
| `target_type` / `target_id` | String(24) / Integer | | |
| `title` | String(200) | NOT NULL | 完整文案（"上传 2 个文件到 设计共建"） |
| `detail` | Text | NULL | |
| `created_at` | DateTime | NOT NULL | |

> 为什么文案直接存 `title` 而不是渲染时拼：文案里的对象名会变（改名/删除），
> 动态流要的是"当时发生了什么"。存快照才是对历史负责。

#### `stat_snapshot` — 统计口径快照（键值结构）

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `key` | String(48) | **PK** | `active_users` / `storage_pct` / `chart_7d`… 共 26 个键 |
| `value_num` | BigInteger | NULL | 数值型（1286） |
| `value_text` | String(64) | NULL | 文本型（"↑4.2% 较上周"、"214,186,203,…"） |
| `delta_text` | String(32) | NULL | 环比文案 |
| `unit` | String(16) | NULL | 人 / 个 / % / 条 / TB |
| `captured_at` | DateTime | NOT NULL | 快照时刻 |

**为什么不建宽表**：后台总览有 26 个指标，其中 7 个是带"↑4.2% 较上周"的复合结构，
还有 1 个是 7 天柱状的 CSV 串。建成 26 列的宽表，每加一个 KPI 就要 ALTER TABLE；
键值结构加指标 = INSERT 一行。**代价是类型不安全**，所以 `value_num` / `value_text` 二选一，
读的时候必须显式判空。

#### `risk_event` — 风险事件

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `level` | String(8) | NOT NULL | `high` / `medium` / `low`，决定左侧色条 |
| `title` | String(120) | NOT NULL | |
| `detail` | String(300) | NOT NULL | |
| `suggestion` | String(300) | NOT NULL | **建议动作**，不只是报警 |
| `related_url` | String(200) | NULL | "去处理"跳转 |
| `actor_text` | String(32) | NOT NULL | "自动标记" / "系统自动处理"，行尾小字 |
| `occurred_at` | DateTime | NOT NULL | |

#### `outbox` — 发件箱

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `id` | Integer | PK | |
| `channel` | String(16) | NOT NULL | `email` / `sms` |
| `to_addr` | String(160) | NOT NULL | 邮箱或脱敏手机号 |
| `subject` | String(200) | NOT NULL | |
| `body` | Text | NOT NULL | |
| `status` | String(20) | NOT NULL, index | 默认 `queued`（**只落表，不发信**） |
| `sent_at` | DateTime | NULL | |
| `created_at` | DateTime | NOT NULL | |

> 演示版**没有真实发信**。后台页脚的"待发 3 条"就是 `COUNT(*) WHERE status='queued'`。
> 接真 MQ 时只需要一个消费者扫这张表 —— 这是标准 transactional outbox 模式。

#### `app_meta` — 键值元信息

| 字段 | 类型 | 约束 | 作用 |
|---|---|---|---|
| `key` | String(48) | **PK** | |
| `value` | Text | NULL | |
| `updated_at` | DateTime | NOT NULL | |

当前 3 行：

| key | value | 为什么需要 |
|---|---|---|
| `seed_version` | `v2` | 启动时比对，相等就整体跳过种子（幂等核心） |
| `demo_anchor` | `2026-10-18T09:00:00Z` | 种子锚点的 UTC 值，排查"时间对不上"时看它 |
| `seeded_at` | `2026-10-18 09:00` | 人看的 |

> **幂等的关键就在 `seed_version`**：`ensure_seed()` 第一件事就是查它。
> 想重灌演示数据，直接把 `app_meta` 里 `seed_version` 的 value 改成空串（`UPDATE app_meta SET value='' WHERE key='seed_version'`），
> 但注意**逐表还会判 `count == 0`**——所以光改版本号不会删你已有的数据，只是重新走一遍空表。

---

## 七、几个必须能讲清楚的设计决策

| # | 问题 | 决策 | 理由 | 代价 |
|---|---|---|---|---|
| 1 | 三种空间怎么存 | 一张 `file_node` + `owner_type/owner_id` | 列表/上传/移动/删除代码全复用 | `owner_type` 无法建 FK，只能应用层保证 |
| 2 | 回收站怎么存 | `deleted_at` 软删除，同表 | 恢复 = 置 NULL，不搬数据、不换 id | 所有查询都必须带 `deleted_at IS NULL`，漏一处就"删了还能看见" |
| 3 | 容量怎么算 | `used_bytes` 含回收站，展示再减 `trash_bytes` | 配额判定要严格，界面要符合直觉 | 两个口径，必须只在一处（`quota.view_of`）做减法 |
| 4 | 权限怎么算 | 角色掩码 + ACL 只收窄（与运算） | 权限单调递减，不会越权递归 | 不能"给某人格外授权"，只能给角色再收窄 |
| 5 | 审计怎么防改 | `prev_hash`→`hash` SHA-256 链 | 改任一条立刻定位断点 | 写入必须串行（`seq` 不能有洞），高并发要加锁 |
| 6 | 会话怎么存 | 签名 Cookie 带 `sid` + `user_session` 落库 | 支持"踢下线"和"记住 30 天" | 每次请求多一次 DB 查询（演示版没做缓存） |
| 7 | 密码怎么存 | argon2id | 抗 GPU 暴力破解 | 每次 ~50ms，登录接口有延迟感（正好也是防爆破手段） |
| 8 | 时间怎么存 | 全部 naive UTC，展示转 UTC+8 | 换时区只改 `TZ_OFFSET` 一处 | 任何 `datetime.now()` 直接用都会错，必须走 `app_time()` |
| 9 | 指标怎么存 | `stat_snapshot` 键值表 | 加 KPI 不用 ALTER TABLE | 类型不安全，读时判空 |
| 10 | 成员人数怎么来的 | `space_member` + `is_shadow` | 头像组要显示 7 人，但只有 4 人有真实行为 | 影子成员的概念需要解释，容易误以为是脏数据 |
| 11 | 为什么要 `app_meta.seed_version` | 版本号比对 | 幂等：重启不重复灌数据 | 改了种子内容必须同时改 `SEED_VERSION`，否则老库不会更新 |

---

## 八、常用查库命令

不需要装任何客户端，Python 自带 sqlite3 就够：

```bash
cd D:/project/vs/personal-space

# 列出确认账号（密码哈希不显示，看前 20 字符确认是 argon2id）
python -c "
import sqlite3; c=sqlite3.connect('data/app.db')
for r in c.execute('select id,username,email,display_name,status,group_name from user order by id'):
    print(r)
"

# 看某个账号的配额真实口径（used 含回收站）
python -c "
import sqlite3; c=sqlite3.connect('data/app.db')
r=c.execute('''select u.username,q.used_bytes,q.trash_bytes,q.used_bytes-q.trash_bytes,q.capacity_bytes
from user u join quota_usage q on q.owner_type='user' and q.owner_id=u.id
where u.username='lin' ''').fetchone()
print(r)
"

# 校验审计哈希链有没有断（返回断点 seq，空 = 完好）
python -c "
import sqlite3; c=sqlite3.connect('data/app.db')
rows=c.execute('select seq,hash,prev_hash from audit_log order by seq').fetchall()
bad=[rows[i][0] for i in range(1,len(rows)) if rows[i][2]!=rows[i-1][1]]
print('断点:', bad or '无，链完好', '总条数:', len(rows))
"

# 看文件树某一层
python -c "
import sqlite3; c=sqlite3.connect('data/app.db')
for r in c.execute(\"select id,name,is_dir,size,deleted_at from file_node where owner_type='user' and owner_id=1 and parent_id is null\"):
    print(r)
"

# 各表行数一览
python -c "
import sqlite3; c=sqlite3.connect('data/app.db')
for (t,) in c.execute(\"select name from sqlite_master where type='table' order by name\"):
    print(f'{t:20s}', c.execute(f'select count(*) from \\\"{t}\\\"').fetchone()[0])
"
```

---

## 九、重置演示数据

### 只想换回干净种子

```bash
cd D:/project/vs/personal-space

# 1) 停后端（Ctrl+C），否则 wal 文件占着
# 2) 备份现有数据
mv data data_bak_$(date +%Y%m%d)

# 3) 重建目录（app.db 会自动建，缩略图和文件占位也会自动补）
mkdir -p data

# 4) 启动后端 → seed 自动跑并自检
uv run uvicorn app.main:app --reload --port 8010
```

启动日志里会打出一行摘要，形如：

```
seed: 完成（user=36, space=4, file_node=380, note=96, ...）· 缩略图 146 张
```

看到 `seed: 已存在（版本一致，跳过）` 说明没重建成功（旧的 `data/app.db` 还在）。

### 只改某个数值

直接 UPDATE，然后**重启服务**（有些值在启动时被读进内存）：

```bash
# 例：把林知远的配额改成 50 GiB
python -c "
import sqlite3; c=sqlite3.connect('data/app.db')
c.execute('update user set quota_bytes = 53687091200 where id=1')
c.execute(\"update quota_usage set capacity_bytes = 53687091200 where owner_type='user' and owner_id=1\")
c.commit(); print('ok')
"
```

⚠️ **不要动这几类字段**，否则启动自检会直接抛错让服务起不来：

- `file_node.size` 的合计（必须精确等于 13,314,004,992 + 1,932,735,283 + 6.2 GiB）
- `file_node` 行数（必须 380：328 未删 + 12 回收站 + 40 空间）
- `audit_log` 的 `seq` / `prev_hash` / `hash`（链必须完整）
- `app_meta.seed_version` 之外的三行行数门槛

真要改就改 `app/db/seed.py` 里的常量（`TARGET_LIVE_BYTES` / `TOTAL_FILE_NODES` 等），
然后按"重置演示数据"重灌一遍。

---

## 十、这份文档不该被当成什么

- **不是安全设计说明书**：里面写的"明文提取码""复用同一密码哈希""登录页显示密码"都是**演示版刻意简化**，
  每条都在 §3.4 给了改造清单。
- **不是迁移脚本**：项目没有 Alembic。改 `app/models/*.py` 的字段后，老 `data/app.db` 不会自动升级，
  只能删库重建（`create_all` 只建不改）。
- **不是完整数据字典**：属性（`@property`，如 `initial` / `is_deleted` / `role_label`）没有列，
  那些是**计算出来的、不落库**。要查全量请看 `app/models/*.py`。

---

**相关文档**：`docs/06-API.md`（接口）、`docs/07-CONFIG.md`（配置）、`docs/02-ARCHITECTURE.md`（架构，历史）
