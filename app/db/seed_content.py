"""种子长文案：逐字取自 PRD §6.5 / §6.7 / §6.9 / §6.10 / §7 的固定内容。

本模块只放**文本与静态结构**，不做任何数据库操作；seed.py 负责落库与校准。
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# §7.1 用户（12 个具名账号；另 24 个分页补充账号在 seed.py 生成）
# ---------------------------------------------------------------------------

# 字段：username, display_name, email, quota_gb, group_name, status, 用途备注
NAMED_USERS: tuple[dict[str, Any], ...] = (
    {
        "username": "lin",
        "display_name": "林知远",
        "email": "lin@zhiyuan.dev",
        "quota_gb": 20,
        "group_name": None,
        "status": "active",
        "role": "前台主用户",
        "note": "默认登录账号，D1–D4 的当事人",
    },
    {
        "username": "chen",
        "display_name": "陈舒",
        "email": "chen.shu@team.dev",
        "quota_gb": 20,
        "group_name": "设计共建",
        "status": "active",
        "role": "前台用户",
        "note": "设计共建 编辑；62% 用量；动态作者",
    },
    {
        "username": "zhou",
        "display_name": "周野",
        "email": "zhou.ye@team.dev",
        "quota_gb": 20,
        "group_name": "低额配额",
        "status": "active",
        "role": "前台用户",
        "note": "设计共建 编辑；95% 用量（赭石）",
    },
    {
        "username": "li",
        "display_name": "李潇",
        "email": "li.yang@team.dev",
        "quota_gb": 20,
        "group_name": "只读访客",
        "status": "active",
        "role": "前台只读访客",
        "note": "设计共建 Viewer；16%",
    },
    {
        "username": "wang",
        "display_name": "王砚",
        "email": "wang.yan@team.dev",
        "quota_gb": 20,
        "group_name": "设计共建",
        "status": "active",
        "role": "前台用户",
        "note": "侵权举报条目上传者",
    },
    {
        "username": "gao",
        "display_name": "高野",
        "email": "gao.ye@team.dev",
        "quota_gb": 20,
        "group_name": None,
        "status": "active",
        "role": "前台用户",
        "note": "证件信息机审条目上传者",
    },
    {
        "username": "wangxiao",
        "display_name": "王骁",
        "email": "wang.xiao@team.dev",
        "quota_gb": 20,
        "group_name": "低额配额",
        "status": "active",
        "role": "前台用户",
        "note": "100% 已满 · 已暂停上传",
    },
    {
        "username": "suxu",
        "display_name": "苏叙",
        "email": "su.xu@team.dev",
        "quota_gb": 20,
        "group_name": None,
        "status": "disabled",
        "role": "前台用户",
        "note": "整行灰示例",
    },
    {
        "username": "u_4821",
        "display_name": "何舟",
        "email": "he.zhou@team.dev",
        "quota_gb": 20,
        "group_name": "低额配额",
        "status": "active",
        "role": "前台用户",
        "note": "风险事件「配额超限已暂停上传」",
    },
    {
        "username": "admin",
        "display_name": "齐活林",
        "email": "admin@zhiyuan.dev",
        "quota_gb": 20,
        "group_name": None,
        "status": "active",
        "role": "超管",
        "note": "后台默认账号",
    },
    {
        "username": "ops",
        "display_name": "运营小陈",
        "email": "ops@zhiyuan.dev",
        "quota_gb": 20,
        "group_name": "运营组",
        "status": "active",
        "role": "组管理员",
        "note": "权限隔离验证",
    },
    {
        "username": "auditor",
        "display_name": "审计老周",
        "email": "auditor@zhiyuan.dev",
        "quota_gb": 20,
        "group_name": "合规组",
        "status": "active",
        "role": "只读审计员",
        "note": "只读验证",
    },
)

# 前台默认密码（README 公示，演示用）
DEMO_PASSWORD = "zhiyuan2026"

# 头像色块（取设计令牌中的色值）
AVATAR_COLORS: tuple[str, ...] = (
    "#14161A",
    "#3D8A5A",
    "#B4703C",
    "#5C6370",
    "#2E6B46",
    "#8F5527",
    "#9AA1AC",
    "#1F2933",
)

# ---------------------------------------------------------------------------
# §7.2 共享空间
# ---------------------------------------------------------------------------

SPACES: tuple[dict[str, Any], ...] = (
    {
        "name": "设计共建",
        "owner": "lin",
        "description": "存放首页改版的设计稿、切图与演示录屏，成员可上传与评论",
        "quota_gb": 50,
        "used_gb": 6.2,
        "status": "active",
    },
    {
        "name": "作业投递箱",
        "owner": "chen",
        "description": "课程作业统一投递与归档，外部同学仅可上传，看不到其他文件",
        "quota_gb": 20,
        "used_gb": 0.8,
        "status": "active",
    },
    {
        "name": "读书会",
        "owner": "zhou",
        "description": "每月共读书目的笔记与书摘，成员可上传与评论",
        "quota_gb": 10,
        "used_gb": 0.4,
        "status": "active",
    },
    {
        "name": "2026 校招",
        "owner": "lin",
        "description": "校招简历与面试材料，仅 HR 与面试官可见",
        "quota_gb": 10,
        "used_gb": 0.1,
        "status": "active",
    },
)

# 成员：space 索引, username, role, is_shadow
# 设计共建共 7 人：4 位可点击成员（成员表 4 行）+ 3 位影子成员。
# 头像组按「最多 5 个 + 其余 +N」展示（5 个 +2 = 7），
# 文件抽屉的「已共享给 设计共建 · 5 人」用 min(成员总数, 5) 派生。
SPACE_MEMBERS: tuple[tuple[int, str, str, bool], ...] = (
    (0, "lin", "owner", False),
    (0, "chen", "editor", False),
    (0, "zhou", "editor", False),
    (0, "li", "viewer", False),
    (0, "wang", "editor", True),
    (0, "gao", "viewer", True),
    (0, "suxu", "viewer", True),
    (1, "chen", "owner", False),
    (1, "wang", "editor", False),
    (1, "gao", "viewer", False),
    (2, "zhou", "owner", False),
    (2, "chen", "editor", False),
    (2, "li", "viewer", False),
    (2, "gao", "viewer", False),
    (3, "lin", "owner", False),
    (3, "zhou", "admin", False),
)

# ACL 收窄示例：space 索引, subject_type, subject_key, actions
PERMISSIONS: tuple[tuple[int, str, str, int], ...] = (
    (0, "role", "viewer", 3),  # viewer 只能查看/下载
    (0, "user", "li", 1),  # 李潇 连下载都被收窄掉
    (1, "role", "viewer", 1),  # 投递箱 viewer 仅可查看
    (2, "role", "viewer", 3),
)

# ---------------------------------------------------------------------------
# §7.6 共享链接（2 条核心 + 6 条补充）
# ---------------------------------------------------------------------------

SHARE_LINKS: tuple[dict[str, Any], ...] = (
    {
        "code": "design-a7f3",
        "title": "设计共建 · 只读分享",
        "space": 0,
        "mode": "preview",
        "need_code": True,
        "access_code": "4826",
        "expires_in_days": 7,
        "status": "active",
    },
    {
        "code": "hw-3k9d",
        "title": "作业投递箱",
        "space": 1,
        "mode": "upload",
        "need_code": False,
        "access_code": None,
        "expires_in_days": None,
        "status": "active",
    },
    {
        "code": "design-k2m8",
        "title": "读书会 · 书摘下载",
        "space": 2,
        "mode": "download",
        "need_code": True,
        "access_code": "7391",
        "expires_in_days": 30,
        "status": "active",
    },
    {
        "code": "read-q4w7",
        "title": "读书会 · 书摘预览",
        "space": 2,
        "mode": "preview",
        "need_code": False,
        "access_code": None,
        "expires_in_days": None,
        "status": "active",
    },
    {
        "code": "job-p8t2",
        "title": "2026 校招 · 简历投递",
        "space": 3,
        "mode": "upload",
        "need_code": True,
        "access_code": "5162",
        "expires_in_days": 30,
        "status": "disabled",
    },
    {
        "code": "design-b5n1",
        "title": "校招旧通道 · 停止使用",
        "space": 3,
        "mode": "download",
        "need_code": False,
        "access_code": None,
        "expires_in_days": None,
        "status": "disabled",
    },
    {
        "code": "read-c3v9",
        "title": "三月共读 · 已结束",
        "space": 2,
        "mode": "preview",
        "need_code": True,
        "access_code": "2048",
        "expires_in_days": -3,
        "status": "expired",
    },
    {
        "code": "hw-r6y4",
        "title": "补交作业通道",
        "space": 1,
        "mode": "upload",
        "need_code": False,
        "access_code": None,
        "expires_in_days": 14,
        "status": "active",
    },
)

# ---------------------------------------------------------------------------
# §7.5 待办（4 条，3 条已完成）
# ---------------------------------------------------------------------------

TODO_TITLES: tuple[tuple[str, bool], ...] = (
    ("回复陈舒的设计评审意见", True),
    ("整理 10 月周会纪要", True),
    ("给「作业投递箱」加提取码", True),
    ("清理回收站中 96 MB 录屏", False),
)

# §7.5 共享动态（D1 三条，逐字）
ACTIVITY_SEED: tuple[dict[str, Any], ...] = (
    {
        "actor": "chen",
        "action": "FILE_UPLOAD",
        "space": 0,
        "title": "上传 3 个文件到 设计共建",
        "minutes_ago": 12,
        "target_type": "space",
        "target_id": 1,
    },
    {
        "actor": "zhou",
        "action": "COMMENT_ADDED",
        "space": 0,
        "title": "评论了 交互说明.docx",
        "minutes_ago": 60,
        "target_type": "file",
        "target_id": 0,
    },
    {
        "actor": "lin",
        "action": "SHARE_CREATED",
        # 共享链接也是「共享动态」，space_id 不能为空，否则 D1 右栏会被过滤掉
        "space": 1,
        "title": "创建了共享链接 作业投递箱",
        "minutes_ago": 468,  # 今天 09:12
        "target_type": "share_link",
        "target_id": 2,
    },
)

# ---------------------------------------------------------------------------
# §7.4 备忘录
# ---------------------------------------------------------------------------

MAIN_NOTE_TITLE = "周会纪要 · 10月16日"

# D3 主角正文：H1 + 2 段 + `待办` 小标题 + 3 checkbox（首条已勾选）+ 1 段 + CSS 代码块
MAIN_NOTE_MD = """# 周会纪要 · 10月16日

本周把重点收在深色模式的令牌收敛上。设计稿已经定稿，剩下的工作是让每个容器都只引用语义别名，不再出现零散的十六进制色值。评审时陈舒指出，抽屉里的元信息对比度偏低，需要把石墨色单独抽出来。

另外确认了下周节奏：周一交出组件库的第一批切图，周三做一次整页走查，周五之前把首页改版的交互说明补齐。录屏演示放在周三下午，时长控制在三分钟以内，重点讲清楚共享空间的权限边界。

## 待办

- [x] 收敛深色模式下的语义令牌，删除散落的色值
- [ ] 补齐抽屉里元信息的对比度，石墨色单独入令牌表
- [ ] 周三整页走查，录制三分钟演示

关于配额，运营侧提醒回收站里的文件仍然占用空间，需要在回收站视图里明确写出来，避免用户误以为删除就释放了容量。

```css
/* 深色模式 token */
--surface: #14161A;
--text: #F5F6F8;
```
"""

RECENT_NOTE_TITLES: tuple[str, ...] = (
    "周会纪要 · 10月16日",
    "深色模式设计要点",
    "读书笔记 ·《置身事内》",
)

NOTEBOOK_NAMES: tuple[str, ...] = ("工作", "读书", "生活", "灵感")

# 工作 44 / 读书 28 / 生活 24
NOTEBOOK_DISTRIBUTION: dict[str, int] = {"工作": 44, "读书": 28, "生活": 24}

TAG_NAMES: tuple[str, ...] = ("工作", "读书", "生活", "设计", "会议", "灵感")

WORK_TITLES: tuple[str, ...] = (
    "周会纪要 · 10月16日",
    "深色模式设计要点",
    "组件库命名规范",
    "首页改版交互说明",
    "配额规则梳理",
    "审核队列 SLA 复盘",
    "共享空间权限矩阵",
    "文件命名约定",
    "抽屉信息层级",
    "空态文案清单",
    "面包屑与返回逻辑",
    "移动端底部 Tab 取舍",
    "令牌收敛清单",
    "评审意见汇总",
    "周报 · 第 41 周",
    "接口字段对齐",
    "审计日志字段说明",
    "风险事件分类",
    "上传失败重试策略",
    "回收站保留期说明",
    "导入导出格式",
    "埋点字段约定",
    "性能预算备忘",
    "对比度检查结果",
    "字体回退方案",
    "图标命名对照",
    "表格列宽约定",
    "筛选器状态保持",
    "批量操作边界",
    "权限提示文案",
    "错误码表",
    "灰度发布计划",
    "发布会讲稿提纲",
    "值班交接单",
    "季度目标拆解",
    "评审排期",
    "组件走查记录",
    "文档目录整理",
    "跨组协作记录",
    "会议决议追踪",
    "上线检查清单",
    "回滚预案",
)

READ_TITLES: tuple[str, ...] = (
    "读书笔记 ·《置身事内》",
    "读书笔记 ·《设计中的设计》",
    "读书笔记 ·《被讨厌的勇气》",
    "读书笔记 ·《人类简史》",
    "读书笔记 ·《写给大家看的设计书》",
    "读书笔记 ·《原则》",
    "读书笔记 ·《思考，快与慢》",
    "读书笔记 ·《万历十五年》",
    "读书笔记 ·《乡土中国》",
    "读书笔记 ·《美的历程》",
    "读书笔记 ·《如何阅读一本书》",
    "读书笔记 ·《影响力》",
    "读书笔记 ·《禅与摩托车维修艺术》",
    "读书笔记 ·《创新者的窘境》",
    "读书笔记 ·《第五项修炼》",
    "读书笔记 ·《金字塔原理》",
    "读书笔记 ·《学习之道》",
    "读书笔记 ·《刻意练习》",
    "读书笔记 ·《心流》",
    "读书笔记 ·《稀缺》",
    "读书笔记 ·《噪声》",
    "读书笔记 ·《架构整洁之道》",
    "读书笔记 ·《人月神话》",
    "读书笔记 ·《代码大全》",
    "读书笔记 ·《重构》",
    "读书笔记 ·《深度工作》",
    "读书笔记 ·《反脆弱》",
)

LIFE_TITLES: tuple[str, ...] = (
    "周末采购清单",
    "十月旅行计划",
    "体检预约记录",
    "家里的绿植",
    "咖啡豆备忘",
    "换季衣物整理",
    "跑步记录 · 十月",
    "厨房收纳改造",
    "送给妈妈的生日礼物",
    "搬家清单",
    "电费与宽带",
    "牙医复诊",
    "电影片单",
    "菜谱 · 番茄牛腩",
    "菜谱 · 手冲参数",
    "朋友聚会安排",
    "相册整理",
    "读书会的场地",
    "换灯泡与修水龙头",
    "驾照换证",
    "年度体检项目",
    "旅行装备清单",
    "宠物疫苗",
    "周末骑行路线",
)

BODY_PARAGRAPHS: tuple[str, ...] = (
    "把结论先写在最上面，细节放后面，回看的时候不用重新读一遍。",
    "这里的取舍基于两条约束：一是断网也要能演示，二是不引入额外的进程。",
    "记录一下当时的判断依据，过两周再来看是否还成立。",
    "需要同步给陈舒的部分单独标出来，避免会上再解释一遍。",
    "暂时没有结论，先留着问题，等下一次评审再定。",
    "数值口径以页面上的真实查询为准，截图不作为依据。",
)

# ---------------------------------------------------------------------------
# §7.7 审核条目（6 条逐字 + 11 条生成）
# ---------------------------------------------------------------------------

REVIEW_VERBATIM: tuple[dict[str, Any], ...] = (
    {
        "queue": "ip",
        "file_name": "2026_品牌视觉提案.pdf",
        "mime": "application/pdf",
        "size_bytes": 19293798,
        "owner_label": "设计共建",
        "uploader": "wang",
        "uploader_label": "王砚",
        "signals": [
            "侵权相似度 87% · 对比外部素材库",
            "被举报 2 次 · 最近 1 小时内",
            "来源 · 版权方投诉工单 #4417",
        ],
        "risk_score": 0.87,
        "source": "版权方投诉工单 #4417",
        "excerpt": "品牌视觉提案的封面与内页版式，含 logo 组合、主色卡与字体层级说明，共 42 页。",
        "wait_minutes": 48,
    },
    {
        "queue": "report",
        "file_name": "课后答案汇总.pdf",
        "mime": "application/pdf",
        "size_bytes": 6501171,
        "owner_label": "作业投递箱",
        "uploader": None,
        "uploader_label": "匿名",
        "signals": ["理由 · 涉密内容（COMM.1）", "被举报 2 次", "风险分 0.72"],
        "risk_score": 0.72,
        "source": "举报工单 #4402",
        "excerpt": "文档包含课程期末试卷的完整参考答案与评分标准，标注了每题得分点。",
        "wait_minutes": 65,
    },
    {
        "queue": "machine",
        "file_name": "IMG_4021.jpg",
        "mime": "image/jpeg",
        "size_bytes": 3250585,
        "owner_label": "个人空间",
        "uploader": "li",
        "uploader_label": "李潇",
        "signals": ["疑似人脸聚集 · 置信度 0.41", "来源 · 机审引擎 v3"],
        "risk_score": 0.41,
        "source": "机审引擎 v3",
        "excerpt": "一张户外合影，画面中识别到多张人脸，未检测到证件或文本信息。",
        "wait_minutes": 92,
    },
    {
        "queue": "machine",
        "file_name": "合同扫描件_副本.pdf",
        "mime": "application/pdf",
        "size_bytes": 2831155,
        "owner_label": "个人空间",
        "uploader": "gao",
        "uploader_label": "高野",
        "signals": ["疑似证件信息 · 置信度 0.38", "来源 · 机审引擎 v3"],
        "risk_score": 0.38,
        "source": "机审引擎 v3",
        "excerpt": "扫描件含身份证正反面与签名页，文字识别到身份证号字段。",
        "wait_minutes": 130,
    },
    {
        "queue": "report",
        "file_name": "公开招聘名录.xlsx",
        "mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "size_bytes": 1258291,
        "owner_label": "设计共建",
        "uploader": "chen",
        "uploader_label": "陈舒",
        "signals": ["疑似违规收集个人信息 · 0.56", "被举报 1 次"],
        "risk_score": 0.56,
        "source": "举报工单 #4390",
        "excerpt": "表格含 240 条姓名、手机号与所在院校字段，来源标注为公开渠道整理。",
        "wait_minutes": 168,
    },
    {
        "queue": "appeal",
        "file_name": "活动现场合影.png",
        "mime": "image/png",
        "size_bytes": 8808038,
        "owner_label": "个人空间",
        "uploader": "zhou",
        "uploader_label": "周野",
        "signals": ["已申诉 1 次 · 申诉理由：本人肖像", "原处置 · 限制可见"],
        "risk_score": 0.20,
        "source": "申诉单 #4388",
        "excerpt": "活动现场合影，上传者为画面中本人，已提交肖像使用授权说明。",
        "wait_minutes": 195,
    },
)

# 其余 11 条生成用模板（字段结构与逐字条目一致）
REVIEW_GENERATED: tuple[dict[str, Any], ...] = (
    {
        "queue": "ip",
        "file_name": "海报模板_电商风.psd",
        "mime": "image/vnd.adobe.photoshop",
        "size_bytes": 41 * 1024 * 1024,
        "owner_label": "设计共建",
        "uploader": "wang",
        "uploader_label": "王砚",
        "signals": ["侵权相似度 79% · 对比外部素材库", "被举报 1 次"],
        "risk_score": 0.79,
        "source": "版权方投诉工单 #4415",
        "excerpt": "海报模板含商用字体与插画素材，素材授权链路未在文档中说明。",
        "wait_minutes": 246,
    },
    {
        "queue": "ip",
        "file_name": "插画素材包.zip",
        "mime": "application/zip",
        "size_bytes": 88 * 1024 * 1024,
        "owner_label": "个人空间",
        "uploader": "wang",
        "uploader_label": "王砚",
        "signals": ["侵权相似度 92% · 逐文件比对命中 14 个", "被举报 3 次"],
        "risk_score": 0.92,
        "source": "版权方投诉工单 #4412",
        "excerpt": "压缩包内含 14 个与外部商业素材库完全一致的矢量插画文件。",
        "wait_minutes": 262,
    },
    {
        "queue": "ip",
        "file_name": "课程讲义_第03章.pdf",
        "mime": "application/pdf",
        "size_bytes": 12 * 1024 * 1024,
        "owner_label": "作业投递箱",
        "uploader": None,
        "uploader_label": "匿名",
        "signals": ["侵权相似度 68% · 与已出版教材章节重合"],
        "risk_score": 0.68,
        "source": "版权方投诉工单 #4409",
        "excerpt": "讲义章节与已出版教材在结构与小节标题上高度重合。",
        "wait_minutes": 288,
    },
    {
        "queue": "ip",
        "file_name": "产品渲染图_客厅.png",
        "mime": "image/png",
        "size_bytes": 26 * 1024 * 1024,
        "owner_label": "设计共建",
        "uploader": "gao",
        "uploader_label": "高野",
        "signals": ["侵权相似度 74% · 场景模型疑似来自外部工程文件"],
        "risk_score": 0.74,
        "source": "版权方投诉工单 #4406",
        "excerpt": "渲染图使用的三维场景与外部团队公开的工程文件高度一致。",
        "wait_minutes": 305,
    },
    {
        "queue": "ip",
        "file_name": "字体合集_可商用.zip",
        "mime": "application/zip",
        "size_bytes": 132 * 1024 * 1024,
        "owner_label": "个人空间",
        "uploader": "wang",
        "uploader_label": "王砚",
        "signals": ["侵权相似度 96% · 含 8 款未授权商用字体", "被举报 5 次"],
        "risk_score": 0.96,
        "source": "版权方投诉工单 #4401",
        "excerpt": "压缩包内 8 款字体的授权范围为个人非商用，与文件名描述不符。",
        "wait_minutes": 331,
    },
    {
        "queue": "ip",
        "file_name": "banner_素材_07.psd",
        "mime": "image/vnd.adobe.photoshop",
        "size_bytes": 18 * 1024 * 1024,
        "owner_label": "设计共建",
        "uploader": "chen",
        "uploader_label": "陈舒",
        "signals": ["侵权相似度 61% · 图层中保留外部作者署名"],
        "risk_score": 0.61,
        "source": "版权方投诉工单 #4398",
        "excerpt": "图层组中保留了外部作者的署名文本，未做二次创作说明。",
        "wait_minutes": 356,
    },
    {
        "queue": "ip",
        "file_name": "品牌手册_旧版.pdf",
        "mime": "application/pdf",
        "size_bytes": 9 * 1024 * 1024,
        "owner_label": "设计共建",
        "uploader": "wang",
        "uploader_label": "王砚",
        "signals": ["侵权相似度 83% · 与客户内部文档一致"],
        "risk_score": 0.83,
        "source": "版权方投诉工单 #4395",
        "excerpt": "文档与客户内部品牌手册在版式与文案上完全一致。",
        "wait_minutes": 380,
    },
    {
        "queue": "report",
        "file_name": "通讯录备份.csv",
        "mime": "text/csv",
        "size_bytes": 2 * 1024 * 1024,
        "owner_label": "个人空间",
        "uploader": "gao",
        "uploader_label": "高野",
        "signals": ["理由 · 涉密内容（COMM.1）", "被举报 1 次"],
        "risk_score": 0.64,
        "source": "举报工单 #4393",
        "excerpt": "文件含 1,800 条联系人记录，包含手机号与所属单位字段。",
        "wait_minutes": 402,
    },
    {
        "queue": "report",
        "file_name": "内部流程说明.docx",
        "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "size_bytes": 786432,
        "owner_label": "设计共建",
        "uploader": "zhou",
        "uploader_label": "周野",
        "signals": ["理由 · 涉密内容（COMM.1）", "被举报 1 次"],
        "risk_score": 0.51,
        "source": "举报工单 #4391",
        "excerpt": "文档描述了内部审批流程与联系人列表，标注为内部资料。",
        "wait_minutes": 418,
    },
    {
        "queue": "report",
        "file_name": "优惠券生成脚本.py",
        "mime": "text/x-python",
        "size_bytes": 40960,
        "owner_label": "作业投递箱",
        "uploader": None,
        "uploader_label": "匿名",
        "signals": ["疑似批量滥用 · 风险分 0.58", "被举报 2 次"],
        "risk_score": 0.58,
        "source": "举报工单 #4389",
        "excerpt": "脚本包含批量领取优惠券的循环逻辑与代理池配置。",
        "wait_minutes": 430,
    },
    {
        "queue": "machine",
        "file_name": "IMG_4102.png",
        "mime": "image/png",
        "size_bytes": 4718592,
        "owner_label": "个人空间",
        "uploader": "chen",
        "uploader_label": "陈舒",
        "signals": ["疑似证件信息 · 置信度 0.44", "来源 · 机审引擎 v3"],
        "risk_score": 0.44,
        "source": "机审引擎 v3",
        "excerpt": "截图含身份证局部区域，图像清晰度较高，可识别部分字段。",
        "wait_minutes": 445,
    },
)

# 上传者 90 天历史（王砚逐字；其余与条目自洽）
USER_RISK: tuple[dict[str, Any], ...] = (
    {
        "username": "wang",
        "warnings": 2,
        "removed": 1,
        "rate": 0.12,
        "note": "此前无同类违规 · 系统建议：转人工复核",
    },
    {
        "username": "chen",
        "warnings": 1,
        "removed": 0,
        "rate": 0.0,
        "note": "首次命中 · 建议以限制可见为主",
    },
    {
        "username": "zhou",
        "warnings": 0,
        "removed": 1,
        "rate": 0.08,
        "note": "已申诉 1 次 · 曾获撤销",
    },
    {
        "username": "gao",
        "warnings": 1,
        "removed": 0,
        "rate": 0.05,
        "note": "两次机器标记均转人工，无处罚记录",
    },
    {
        "username": "li",
        "warnings": 0,
        "removed": 0,
        "rate": 0.0,
        "note": "此前无违规记录",
    },
    {
        "username": "lin",
        "warnings": 0,
        "removed": 0,
        "rate": 0.0,
        "note": "空间所有者，无违规记录",
    },
    {
        "username": "wangxiao",
        "warnings": 3,
        "removed": 2,
        "rate": 0.21,
        "note": "近 90 天两次移除 · 建议收紧上传权限",
    },
    {
        "username": "suxu",
        "warnings": 1,
        "removed": 0,
        "rate": 0.0,
        "note": "账号已禁用，历史记录保留",
    },
    {
        "username": "u_4821",
        "warnings": 2,
        "removed": 1,
        "rate": 0.15,
        "note": "配额相关告警 2 次",
    },
    {
        "username": "admin",
        "warnings": 0,
        "removed": 0,
        "rate": 0.0,
        "note": "后台账号，无内容上传记录",
    },
    {
        "username": "ops",
        "warnings": 0,
        "removed": 0,
        "rate": 0.0,
        "note": "后台账号，无内容上传记录",
    },
    {
        "username": "auditor",
        "warnings": 0,
        "removed": 0,
        "rate": 0.0,
        "note": "后台账号，无内容上传记录",
    },
)

# ---------------------------------------------------------------------------
# §6.7 风险事件（3 条逐字）
# ---------------------------------------------------------------------------

RISK_EVENTS: tuple[dict[str, Any], ...] = (
    {
        "level": "high",
        "title": "疑似批量注册",
        "detail": "同一 IP 段新增 12 个账号",
        "suggestion": "冻结该 IP 段的注册通道 24 小时，并对 12 个账号做人工核验",
        "related_url": "/admin/users?filter=all&q=u_48",
        "actor_text": "自动标记",
        "clock": "17:02:00",
    },
    {
        "level": "medium",
        "title": "共享链接异常流量",
        "detail": "作业投递箱 1,208 次/小时",
        "suggestion": "将投递箱链接限速至 100 次/小时，观察 2 小时后解除",
        "related_url": "/spaces/2",
        "actor_text": "自动标记",
        "clock": "16:41:00",
    },
    {
        "level": "low",
        "title": "用户 u_4821 配额超限，已暂停其上传",
        "detail": "已用 20.0 / 20 GB，最后一次上传被拒绝",
        "suggestion": "通知用户清理回收站，或将其配额调整为 50 GB",
        "related_url": "/admin/users?filter=all&q=u_4821",
        "actor_text": "系统自动处理",
        "clock": "15:26:00",
    },
)

# ---------------------------------------------------------------------------
# §6.10 审计日志（8 条逐字）
# ---------------------------------------------------------------------------

AUDIT_VERBATIM: tuple[dict[str, Any], ...] = (
    {
        "action": "CONTENT_FLAGGED",
        "actor_name": "系统自动",
        "actor_role": "system",
        "target_type": "review_item",
        "target_id": 1,
        "target_label": "file_8812",
        "status_before": "正常",
        "status_after": "待审",
        "reason_code": "IP.3",
        "before": {"visibility": "normal", "status": "active"},
        "after": {"visibility": "normal", "status": "pending"},
        "clock": "17:02:11",
    },
    {
        "action": "DECISION_APPLIED",
        "actor_name": "林知远",
        "actor_role": "superadmin",
        "target_type": "review_item",
        "target_id": 1,
        "target_label": "file_8812",
        "status_before": "待审",
        "status_after": "已删除",
        "reason_code": "IP.3",
        "before": {"status": "pending", "reason_code": None},
        "after": {"status": "removed", "reason_code": "IP.3"},
        "clock": "16:48:03",
    },
    {
        "action": "LINK_THROTTLED",
        "actor_name": "系统自动",
        "actor_role": "system",
        "target_type": "share_link",
        "target_id": 2,
        "target_label": "link_7c31",
        "status_before": "开放",
        "status_after": "限速 100 次/小时",
        "reason_code": "OPS.2",
        "before": {"rate_limit": None, "status": "active"},
        "after": {"rate_limit": 100, "status": "active"},
        "clock": "16:41:55",
    },
    {
        "action": "UPLOAD_SUSPENDED",
        "actor_name": "系统自动",
        "actor_role": "system",
        "target_type": "user",
        "target_id": 9,
        "target_label": "u_4821",
        "status_before": "可上传",
        "status_after": "已暂停",
        "reason_code": "QUOTA.9",
        "before": {"upload_allowed": True, "used_pct": 100},
        "after": {"upload_allowed": False, "used_pct": 100},
        "clock": "15:28:07",
    },
    {
        "action": "LOGIN_NEW_DEVICE",
        "actor_name": "李潇",
        "actor_role": "user",
        "target_type": "user_session",
        "target_id": 4,
        "target_label": "u_3391",
        "status_before": "新设备放行",
        "status_after": "已发送邮件通知",
        "reason_code": "AUTH.4",
        "before": {"device": "new", "notified": False},
        "after": {"device": "new", "notified": True},
        "clock": "14:35:19",
    },
    {
        "action": "USER_DISABLED",
        "actor_name": "林知远",
        "actor_role": "superadmin",
        "target_type": "user",
        "target_id": 8,
        "target_label": "u_7745",
        "status_before": "正常",
        "status_after": "已禁用",
        "reason_code": "ABUSE.1",
        "before": {"status": "active"},
        "after": {"status": "disabled"},
        "clock": "11:08:42",
    },
    {
        "action": "SPACE_OWNER_CHANGED",
        "actor_name": "陈舒",
        "actor_role": "group_admin",
        "target_type": "space",
        "target_id": 1,
        "target_label": "space_1204",
        "status_before": "周野",
        "status_after": "设计共建（团队持有）",
        "reason_code": "OWN.1",
        "before": {"owner": "周野"},
        "after": {"owner": "设计共建（团队持有）"},
        "clock": "10:52:30",
    },
    {
        "action": "QUOTA_CHANGED",
        "actor_name": "系统自动",
        "actor_role": "system",
        "target_type": "user",
        "target_id": 9,
        "target_label": "u_4821",
        "status_before": "20 GB",
        "status_after": "50 GB",
        "reason_code": "PLAN.2",
        "before": {"quota_gb": 20},
        "after": {"quota_gb": 50},
        "clock": "09:31:08",
    },
)

# 生成 1,276 条审计时使用的动作池
AUDIT_GENERATED_ACTIONS: tuple[str, ...] = (
    "CONTENT_FLAGGED",
    "DECISION_APPLIED",
    "LINK_THROTTLED",
    "UPLOAD_SUSPENDED",
    "LOGIN_NEW_DEVICE",
    "USER_DISABLED",
    "USER_ENABLED",
    "SPACE_OWNER_CHANGED",
    "QUOTA_CHANGED",
    "AUDIT_EXPORTED",
    "MEMBER_ROLE_CHANGED",
    "SHARE_CREATED",
)

AUDIT_ACTORS: tuple[tuple[str, str], ...] = (
    ("齐活林", "superadmin"),
    ("运营小陈", "group_admin"),
    ("审计老周", "readonly_auditor"),
    ("SYSTEM", "system"),
)

# 生成条目的对象名池
AUDIT_TARGET_LABELS: dict[str, tuple[str, ...]] = {
    "CONTENT_FLAGGED": ("2026_品牌视觉提案.pdf", "课后答案汇总.pdf", "IMG_4021.jpg"),
    "DECISION_APPLIED": ("2026_品牌视觉提案.pdf", "公开招聘名录.xlsx", "前后端接口文档"),
    "LINK_THROTTLED": ("作业投递箱", "设计共建 · 只读分享", "旧版切图 · 停止使用"),
    "UPLOAD_SUSPENDED": ("王骁", "何舟", "周野"),
    "LOGIN_NEW_DEVICE": ("MacBook · 北京", "iPhone · 上海", "iPad · 杭州"),
    "USER_DISABLED": ("苏叙", "临时账号 u_5102"),
    "USER_ENABLED": ("苏叙", "临时账号 u_5102"),
    "SPACE_OWNER_CHANGED": ("设计共建", "读书会"),
    "QUOTA_CHANGED": ("周野", "王骁", "陈舒"),
    "AUDIT_EXPORTED": ("audit_20261018.csv", "audit_20261017.csv"),
    "MEMBER_ROLE_CHANGED": ("陈舒 · 编辑", "李潇 · 只读", "高野 · 只读"),
    "SHARE_CREATED": ("design-a7f3", "hw-3k9d", "design-k2m8"),
}

# 生成条目的状态变更与理由码
AUDIT_STATUS: dict[str, tuple[str, str, str]] = {
    "CONTENT_FLAGGED": ("正常", "待审", "IP.3"),
    "DECISION_APPLIED": ("待审", "已删除", "IP.3"),
    "LINK_THROTTLED": ("开放", "限速 100 次/小时", "OPS.2"),
    "UPLOAD_SUSPENDED": ("可上传", "已暂停", "QUOTA.9"),
    "LOGIN_NEW_DEVICE": ("新设备放行", "已发送邮件通知", "AUTH.4"),
    "USER_DISABLED": ("正常", "已禁用", "ABUSE.1"),
    "USER_ENABLED": ("已禁用", "正常", "ABUSE.1"),
    "SPACE_OWNER_CHANGED": ("周野", "设计共建（团队持有）", "OWN.1"),
    "QUOTA_CHANGED": ("20 GB", "50 GB", "PLAN.2"),
    "AUDIT_EXPORTED": ("—", "已导出", "OPS.2"),
    "MEMBER_ROLE_CHANGED": ("编辑", "只读", "OWN.1"),
    "SHARE_CREATED": ("—", "生效中", "OPS.2"),
}

# ---------------------------------------------------------------------------
# §6.8 配额规则卡（4 条逐字）
# ---------------------------------------------------------------------------

QUOTA_RULES: tuple[str, ...] = (
    "只有用户自己上传的文件计入其配额，他人共享给他的文件计入共享方",
    "回收站内的文件仍占用配额，清空后才释放",
    "缩略图、临时文件与加密密钥约占 10% 磁盘空间，但不计入用户配额",
    "外部挂载存储默认不计入配额，可在系统设置中切换",
)

# §6.6 共享空间文件归属说明（逐字）
SPACE_OWNERSHIP_NOTE = (
    "文件属于空间本身而不是个人，成员退出或被移除时文件仍留在空间里，"
    "不会因个人账号变动而丢失。"
)

__all__ = [
    "NAMED_USERS",
    "DEMO_PASSWORD",
    "AVATAR_COLORS",
    "SPACES",
    "SPACE_MEMBERS",
    "PERMISSIONS",
    "SHARE_LINKS",
    "TODO_TITLES",
    "ACTIVITY_SEED",
    "MAIN_NOTE_TITLE",
    "MAIN_NOTE_MD",
    "RECENT_NOTE_TITLES",
    "NOTEBOOK_NAMES",
    "NOTEBOOK_DISTRIBUTION",
    "TAG_NAMES",
    "WORK_TITLES",
    "READ_TITLES",
    "LIFE_TITLES",
    "BODY_PARAGRAPHS",
    "REVIEW_VERBATIM",
    "REVIEW_GENERATED",
    "USER_RISK",
    "RISK_EVENTS",
    "AUDIT_VERBATIM",
    "AUDIT_GENERATED_ACTIONS",
    "AUDIT_ACTORS",
    "AUDIT_TARGET_LABELS",
    "AUDIT_STATUS",
    "QUOTA_RULES",
    "SPACE_OWNERSHIP_NOTE",
]
