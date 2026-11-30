# 07 · 配置文档（哪些能改、改了会怎样、在哪个文件）

> 适用版本：v1.0.0
>
> 一句话结论：**业务配置几乎全在 `app/config.py`**，用 `.env` 或环境变量以 `PS_` 前缀覆盖；
> **端口与前端行为在 `docker-compose.yml` / `frontend/vite.config.js`**；
> **真正的常量（角色能力、限流次数、演示种子）在代码里**，改它属于改代码。

---

## 1. 配置从哪来（三层，优先级从低到高）

```
app/config.py 的 Settings 默认值   ←  能被覆盖  .env 文件  ←  能被覆盖  进程环境变量（compose 的 environment）
```

| 层 | 位置 | 适合放什么 |
|---|---|---|
| 默认值 | `app/config.py`（`class Settings`） | 兜底的开发默认值，**所有项都有默认值**，所以没有 `.env` 也能跑 |
| `.env` | 项目根 `.env`（已被 `.gitignore` 忽略，模板见 `.env.example`） | 本机个人偏好：品牌名、密钥、数据路径 |
| 环境变量 | `docker-compose.yml` 的 `environment:`，或 shell `export PS_XXX=...` | 部署期注入（优先级最高） |

**命名规则**：字段名加 `PS_` 前缀。`SECRET_KEY` → `PS_SECRET_KEY`，`APP_NAME` → `PS_APP_NAME`。
类型按字段声明自动转换（`bool` 认 `true/false`，`int` 认数字）。

```powershell
# 只对本次启动生效，不改任何文件
$env:PS_APP_NAME = "我的空间"; uv run uvicorn app.main:app --port 8010
```

---

## 2. 端口（最常改的一项）

**没有"一个地方改完全生效"的开关** —— 端口出现在三处，因为它们分属三个进程：

| # | 位置 | 现在是什么 | 作用 |
|---|---|---|---|
| 1 | `docker-compose.yml` → `services.api.ports` | `"8010:8000"` | 左边＝宿主机端口，右边＝容器内 uvicorn 端口（固定 8000，**只改左边**） |
| 2 | `frontend/vite.config.js` → `server.proxy` | 3 个 `target: 'http://127.0.0.1:8000'` | `npm run dev`（5173）把 `/api`、`/thumb`、审计 CSV 转给后端 |
| 3 | `frontend/vite.config.js` → `preview.proxy` | 同上 3 个 | `npm run preview`（4173）同理 |

本地不用容器时还有第 4 处（命令行动态指定，不落文件）：

```powershell
uv run uvicorn app.main:app --reload          # 默认 8000
```

### 改成别的端口会怎样

| 改动 | 影响 | 需要注意 |
|---|---|---|
| 只改 `docker-compose.yml` 左边 | 容器换端口，宿主机其它客户端全部连不上 | 前端代理若不动，`npm run dev` 的请求会 502 |
| 只改 `vite.config.js` | 前端把请求发给新端口 | 后端没在新端口监听 → 代理 502（控制台 `ECONNREFUSED`） |
| 三处都改 | 全链路一致 | 改完前端必须**重启 dev/preview**（Vite 不热重载配置文件） |

### 为什么代理指 8000、容器却在 8010

8000 是"本地 `uvicorn` 直接跑"的默认端口，容器把**内部** 8000 映射到宿主 **8010**，两者因此可以同时活着
（宿主端口不冲突）。代价是**数据是两份**：

| 你连的是 | 数据库 | 存储目录 |
|---|---|---|
| `127.0.0.1:8000`（本地进程） | `data/app.db` | `data/files`、`data/thumbs` |
| `127.0.0.1:8010`（容器） | 命名卷 `zhiyuan-api-data` 里的 `app.db` | 宿主 `D:/store/zhiyuan`（bind mount） |

所以「Vite 代理指 8000」时你看到的是**本地库**，跟 `localhost:8010` 打开的不是同一套数据。
排查"数据对不上"时，第一件事就是确认自己连的是哪一个。

> 分辨办法：`docker ps --filter name=zhiyuan-api` 有输出 → 8010 那套活着；
> 端口归属看 `netstat -ano | findstr :8000`（python.exe = 本地进程，`com.docker.backend` = 容器）。

### 验证是否改对了

```powershell
docker compose -p zhiyuan-api ps                  # 看 PORTS 列是不是 0.0.0.0:8010->8000/tcp
curl --noproxy '*' http://127.0.0.1:8010/healthz  # 期望 {"ok":true,...}
curl --noproxy '*' -o /dev/null -w "%{http_code}" http://127.0.0.1:8010/space  # 期望 404（说明是后端）
```

容器改端口要重建（改 `ports` 后 `docker compose -p zhiyuan-api up -d` 会自动 recreate），
改 `vite.config.js` 只需重启前端进程。

---

## 3. 品牌名称与文案

全部在 `app/config.py`，改完**重启后端**即可，前端通过 `GET /api/bootstrap` 的 `brand` 拿到。

| 环境变量 | 字段 | 默认值 | 出现在哪 |
|---|---|---|---|
| `PS_APP_NAME` | `APP_NAME` | `知远空间` | 前台侧栏品牌、页面标题后缀、`/` 指路牌的 `service` |
| `PS_APP_NAME_LOGIN` | `APP_NAME_LOGIN` | `纸间` | 登录页大标题 |
| `PS_APP_NAME_ADMIN` | `APP_NAME_ADMIN` | `纸间 · 管理后台` | 后台侧栏 + 后台页脚 |
| `PS_APP_TAGLINE` | `APP_TAGLINE` | 见配置 | 登录页副标题 |
| `PS_ICP_TEXT` | `ICP_TEXT` | `京ICP备00000000号-1` | 前台/后台页脚 |

### 改品牌名要动两处（重要）

`frontend/index.html` 第 6 行有一份**硬编码**的 `<title>知远空间</title>`：

- 它的作用是"JS 还没跑起来时浏览器标签页显示什么"；
- 不改成新名字，首屏会闪一下旧品牌，之后才被 Vue 改写（`route.meta.title` + `brand.app_name`）。

```html
<title>知远空间</title>   <!-- frontend/index.html:6，改品牌时同步改这里 -->
```

### 哪些东西**不会**跟着变

种子数据里已经落库的中文文案**不会**随配置改变，例如：空间名（「品牌视觉资产库」）、
笔记标题、审计事件描述、`SPACE_OWNERSHIP_NOTE`（`app/db/seed_content.py:1066`）。
它们属于"内容"而不是"配置"。真要改：

```powershell
docker compose -p zhiyuan-api down -v   # 删卷
docker compose -p zhiyuan-api up -d     # 重新建表 + 按 seed_content.py 重新注种
```
（本地跑则删 `data/app.db` 后重启，其余 `data/files`、`data/thumbs` 会重新生成占位文件。）

---

## 4. 安全相关

| 环境变量 | 默认 | 什么时候必须改 | 改了会怎样 |
|---|---|---|---|
| `PS_SECRET_KEY` | `demo-only-insecure-secret-key-change-me` | **对外暴露前必须改** | 所有已签发 Cookie 立即失效，全员重新登录 |
| `PS_COOKIE_SECURE` | `false` | 上 HTTPS 后改 `true` | Cookie 只在加密连接发送；http 下登录会失败（表现为 401 循环） |
| `PS_SESSION_MAX_AGE_DAYS` | `7` | 想缩短默认会话时长 | 已存在的 Cookie 不受影响，只影响新签名 |
| `PS_SESSION_REMEMBER_DAYS` | `30` | 同上（勾选"记住我"时） | 同上 |
| `PS_SESSION_COOKIE` | `zsid` | 同域部署多套实例时错开 | 前端不硬编码 Cookie 名，安全；但已有会话会失效 |
| `PS_THEME_COOKIE` | `zs_theme` | 同上 | 主题偏好重置 |

生成密钥：

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

放到 `docker-compose.yml` 的 `PS_SECRET_KEY`，或 `.env` 里 `PS_SECRET_KEY=...`。

---

## 5. 数据位置

| 环境变量 | 默认（相对项目根） | 说明 |
|---|---|---|
| `PS_DB_URL` | `sqlite+aiosqlite:///<根>/data/app.db` | 换成别的库要自己保证驱动已安装（当前只装了 aiosqlite） |
| `PS_STORAGE_DIR` | `<根>/data/files` | 文件占位内容 |
| `PS_THUMB_DIR` | `<根>/data/thumbs` | 缩略图 PNG |
| `PS_EXPORT_DIR` | `<根>/data/exports` | 导出落地目录 |

### ⚠️ 一个必须知道的限制

`app/config.py` 里的 `DATA_DIR` 是**模块级常量**（`BASE_DIR / "data"`），不是配置项。
启动时 `_ensure_dirs()` 创建的是「`DATA_DIR` + 你覆盖的那三个」，**不会**创建你新指定的父目录。

所以把数据搬走时，**四个都写绝对路径**，并先手工建好目录：

```env
PS_DB_URL=sqlite+aiosqlite:///D:/data/zhiyuan/app.db
PS_STORAGE_DIR=D:/data/zhiyuan/files
PS_THUMB_DIR=D:/data/zhiyuan/thumbs
PS_EXPORT_DIR=D:/data/zhiyuan/exports
```

容器里走的是**两段挂载**（见 `docker-compose.yml`），分工不是随手定的：

| 容器内路径 | 宿主机落点 | 挂载类型 | 为什么 |
|---|---|---|---|
| `/app/data` | 命名卷 `zhiyuan-api-data` | named volume | SQLite 的 WAL 依赖共享内存映射（`-shm`），放到 Windows 目录 bind mount（9p / virtiofs）上文件锁不可靠，会出现 `database is locked` |
| `/data-store` | `D:/store/zhiyuan` | bind mount | 只有这里会持续变大（上传文件 + 缩略图 + 导出），放 D 盘不占 C 盘 |

对应三个环境变量在 compose 里已写成 `/data-store/files`、`/data-store/thumbs`、`/data-store/exports`。
换宿主机目录只改 bind mount 左边那一行即可，**不要把 `/app/data` 也改成 bind mount**——
那条 `database is locked` 就是这么来的。

| 宿主机目录 | 内容 |
|---|---|
| `D:/store/zhiyuan/files` | 上传的原文件（`u{id}/...` 与 `space{id}/...`） |
| `D:/store/zhiyuan/thumbs` | 160px 缩略图 PNG |
| `D:/store/zhiyuan/exports` | 审计 CSV 等导出产物 |

### 5.1 演示种子与首启管理员（上线必设）

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `PS_SEED_DEMO_DATA` | `true` | `true` = 首次启动幂等注入演示数据：36 个演示账号（口令 `zhiyuan2026`）、林知远个人空间 12.4 GiB 假容量基线、1,284 条审计哈希链等。`false` = **只建目录 + 建表**，一行数据都不写 |
| `PS_BOOTSTRAP_ADMIN_EMAIL` | 空 | 首启超级管理员的登录邮箱。**仅当 `admin_user` 表为空时生效一次**（幂等，重复启动不会重复创建） |
| `PS_BOOTSTRAP_ADMIN_PASSWORD` | 空 | 同上，明文至少 8 位（落库为 argon2id 哈希）。建好后请立刻从部署环境移除 |

- 生产部署必须设 `PS_SEED_DEMO_DATA=false`，否则演示账号与假占用会进正式库；
  此时 `/healthz` 的 `seed` 返回 `"disabled"`（不是 `"v2"`，避免运维误判成种子就绪）。
- 关掉种子后库里**没有任何账号**，而 `POST /api/admin/users` 需要已登录的管理员 ——
  所以空库首启必须靠 `PS_BOOTSTRAP_ADMIN_*` 引导出第一个超管：它会建
  `User`（`quota_bytes=20 GiB`）+ `QuotaUsage(0 / 20 GiB)` + `AdminUser(superadmin)`，
  并写一条 `actor_name=SYSTEM`、`action=ADMIN_BOOTSTRAPPED` 的审计（哈希链照常可校验）。
- 引导的三种状态都不会被静默吞掉：`admin_user` 非空 → 跳过（debug 日志）；
  两个变量都空 → 跳过（默认演示路径，不打 ERROR）；只配一个 / 密码不足 8 位 →
  **ERROR 日志但不阻断启动**（服务能起，只是没有后台管理员）。
- `PS_SEED_DEMO_DATA=false` 而 `PS_DEMO_MODE` 仍为 `true` 时，启动日志会打 WARNING：
  空库叠着冻结时钟是矛盾组合，生产应两个一起关。

---

## 6. 业务上限

| 环境变量 | 默认 | 改了会怎样 | 什么时候改 |
|---|---|---|---|
| `PS_UPLOAD_MAX_MB` | `10` | 上传体积上限；超限 → 413；同时会通过 `bootstrap` 下发到前端（前端"最大 10MB"提示自动跟着变） | 演示大文件时调大 |
| `PS_TRASH_RETENTION_DAYS` | `30` | 回收站保留天数（列表里"30 天后自动清理"的文案来源） | 想演示"即将过期"时调小 |

配额（每个用户多少 GB）**不在这里**：它是数据，落在 `users.quota_bytes`，
种子值在 `app/db/seed_content.py` 的 `"quota_gb"`（默认每人 20GB），后台页面也能改（`POST /api/admin/users/{id}`）。
配额水位配色阈值在 `app/services/quota.py: WARN_THRESHOLD = 90`（≥90 赭石、=100 实心）。

---

## 7. 演示时钟（改时间必看）

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `PS_DEMO_MODE` | `true` | true = 所有"现在"固定为 `DEMO_NOW` |
| `PS_DEMO_NOW` | `2026-10-18T17:00:00+08:00` | 演示锚点 |
| `PS_TZ_OFFSET` | `8` | 展示时区偏移（落库仍是 naive UTC） |

影响面**非常大**，因为下面这些全都是从它推导的：

- 首页问候语（下午好）、日期行、最近文件的"12 分钟前 / 昨天 15:40"
- 审计日志的时间列、"最近 24 小时"筛选窗口
- 回收站"还剩 28 天"、分享链接"3 天后过期"
- 统计卡的"较上周 +12%"

> **改成 `PS_DEMO_MODE=false` 的后果**：页面时间变成真实系统时间，与设计稿/PRD 对不上，
> 且种子数据的时间戳固定在 2026-10-18，会出现"最近文件是 3 天前/未来"的错位。
> 想在演示里"时间往前走"，请改 `PS_DEMO_NOW`（保持 `DEMO_MODE=true`），不要把 DEMO_MODE 关掉。

---

## 8. 代码里的常量（不是环境变量，改它=改代码）

| 常量 | 位置 | 值 | 作用 |
|---|---|---|---|
| `SEED_VERSION` | `app/db/seed.py` | `v2` | 与库里 `app_meta.seed_version` 不同则自动补种；**重注种子后要 +1** |
| `LOCK_SECONDS` | `app/services/auth.py` | `3` | 登录失败达到上限后的锁定秒数（返回给按钮倒计时） |
| `MAX_CODE_ATTEMPTS` | `app/services/share.py` | `5` | 分享提取码允许试错次数 |
| `GRANT_MAX_AGE` | `app/services/share.py` | `1800` | 提取码通过后授权有效期（秒） |
| `PER_PAGE` | `app/services/admin.py` | `20` | 后台用户列表默认每页条数（接口可临时覆盖） |
| `WARN_THRESHOLD` | `app/services/quota.py` | `90` | 配额水位"接近上限"阈值 |
| `ADMIN_CAPS` | `app/services/permission.py` | 见文件 | 后台三种角色的能力位（超管 / 组管理员 / 只读审计员） |
| `ROLE_LABELS` | `app/models/space.py`、`app/services/audit.py` | 见文件 | 空间角色与后台角色的中文名 |
| `PROTAGONIST_NOTE_ID` | `app/api/note.py` | `1` | 无 `?note=` 时默认打开的"主角笔记" |
| `DEMO_PASSWORD` | `app/db/seed_content.py` | `zhiyuan2026` | 演示账号统一密码（登录页会显示） |
| `SPACE_OWNERSHIP_NOTE` | `app/db/seed_content.py` | 见文件 | D4 空间页的归属说明文案 |

改 `ADMIN_CAPS` 会同时改变前端"按钮显不显示"（`meta.cap`）与后端"API 拦不拦"（`assert_admin`），
两边读的是同一份定义 —— 但前端是通过 `bootstrap.admin.caps` 拿到的，**改完要重启后端**。

---

## 9. 前端配置（`frontend/vite.config.js` + `package.json`）

| 项 | 现在 | 改了会怎样 |
|---|---|---|
| `base` | `'/'` | 部署到子路径（如 `/app/`）时改成对应前缀，否则资源全 404 |
| `build.outDir` | `'dist'` | 产物目录；改它要同步改部署脚本 |
| `build.assetsDir` | `'assets'` | JS/CSS 子目录 |
| `build.target` | `'es2020'` | 兼容更老浏览器就往下调（体积会变大） |
| `server.port` | `5173`（`strictPort: true`） | 换开发端口；`strictPort` 保证占用时直接报错而不是悄悄换号 |
| `server.proxy` / `preview.proxy` | 三项，`changeOrigin: false` | **`changeOrigin` 不能改 true**：会把 `Host` 改写成后端地址，导致 `Origin` 与 `Host` 不同源，所有 POST 403 |
| `package.json` 的 `scripts` | `dev` / `watch` / `build` / `preview` | `watch` 是"改前端自动重建"，产物仍落 `dist` |

`frontend/public/` 下的文件（三份设计系统 CSS + `favicon.svg`）会被**原样拷贝**到 `dist/`，
改名或删文件会直接 404 —— `tests/test_spa_build.py` 会拦住这类误删。

---

## 10. 速查表：我想……改哪里

| 我想 | 改这个 | 生效方式 |
|---|---|---|
| 换访问端口 | `docker-compose.yml` 的 `ports` 左边 + `frontend/vite.config.js` 两处 proxy | 重建容器 / 重启前端 |
| 换网站名字 | `.env` 的 `PS_APP_NAME`（+ `APP_NAME_LOGIN/ADMIN`）+ `frontend/index.html` 的 `<title>` | 重启后端 + 重新构建前端 |
| 换页脚备案号 | `.env` 的 `PS_ICP_TEXT` | 重启后端 |
| 换演示密码/账号 | `app/db/seed_content.py` + `SEED_VERSION` +1 | 重注种子（`down -v`） |
| 换每人配额 | 后台改（运行时），或 `seed_content.py` 的 `quota_gb`（种子） | 即时 / 重注种子 |
| 调大上传上限 | `.env` 的 `PS_UPLOAD_MAX_MB` | 重启后端 |
| 把时间改成别的日期 | `.env` 的 `PS_DEMO_NOW` | 重启后端 |
| 换数据目录 | `.env` 的 `PS_DB_URL/PS_STORAGE_DIR/PS_THUMB_DIR/PS_EXPORT_DIR`（四个都写绝对路径） | 建好目录后重启 |
| 让会话更短 | `.env` 的 `PS_SESSION_MAX_AGE_DAYS` | 重启后端（旧 Cookie 仍有效至过期） |
| 加一个后台能力位 | `app/services/permission.py: ADMIN_CAPS` + 前端 `meta.cap` | 重启后端 |
| 换开发服务器端口 | `frontend/vite.config.js` 的 `server.port` | 重启 `npm run dev` |
| 换 SQLite 为 PostgreSQL | `PS_DB_URL` + 装驱动 + 改 `app/db/session.py` 的引擎参数 | 改代码，非纯配置 |

---

## 11. 生效方式对照

| 改了 | 要不要重启 | 备注 |
|---|---|---|
| `.env` / 环境变量 | ✅ 重启后端 | `Settings` 在 import 时实例化，运行中不重读 |
| `app/config.py` | ✅ 重启后端 | 同上 |
| `docker-compose.yml` | ✅ `up -d`（自动 recreate） | 改 `ports` / `environment` / `volumes` 都会重建容器 |
| `frontend/vite.config.js` | ✅ 重启 dev/preview | Vite 不热重载配置文件 |
| `frontend/src/**` | ❌ 自动热更新（dev）；生产要 `npm run build` | |
| `frontend/index.html`、`frontend/public/**` | ❌ 同上 | |
| `app/db/seed_content.py` | ✅ 重启 + `SEED_VERSION` +1 | 否则 `ensure_seed` 认为版本一致会跳过 |
| `app/**` Python 代码 | ✅ 重启（`--reload` 会自动） | 容器内没有 `--reload`，要 `up -d --build` |

> 配置改完不确定有没有生效，最快的确认方式：
> `curl --noproxy '*' http://127.0.0.1:<端口>/api/bootstrap` —— `brand` 里就是当前生效的品牌值。
