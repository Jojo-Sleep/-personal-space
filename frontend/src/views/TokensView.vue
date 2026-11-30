<script setup>
/**
 * T1 设计令牌总览（视觉回归基线页）。
 *
 * 五组常量原样搬自 `app/web/public.py`（该文件在 B7 已删除），
 * 这是**唯一允许出现 HEX 色值**的页面（对应 `tokens.css` 是唯一允许 HEX 的样式文件）。
 * 纯静态，无接口请求。
 */
import Badge from '@/components/Badge.vue'
import Chip from '@/components/Chip.vue'
import EmptyState from '@/components/EmptyState.vue'
import Icon from '@/components/Icon.vue'
import ProgressBar from '@/components/ProgressBar.vue'
import { useThemeStore } from '@/stores/theme'

const theme = useThemeStore()

/** 色板：6 中性 + 2 信号（含加深变体）。 */
const tokenColors = [
  { name: '纸白', en: 'Paper', value: '#FFFFFF', usage: '卡片与内容底色（surface）' },
  { name: '底纹', en: 'Canvas', value: '#F7F8FA', usage: '页面背景、次级容器（bg / surface-2）' },
  { name: '发丝', en: 'Hairline', value: '#E8EAEE', usage: '分割线、描边、表格行线（border）' },
  { name: '铅灰', en: 'Lead', value: '#9AA1AC', usage: '占位符、禁用态、纯装饰（不可用于正文）' },
  { name: '石墨', en: 'Graphite', value: '#5C6370', usage: '可读元数据：大小、时间、计数（text-muted）' },
  { name: '墨黑', en: 'Ink', value: '#14161A', usage: '正文、主按钮、当前态（text / btn-primary）' },
  { name: '苔绿', en: 'Moss', value: '#3D8A5A', usage: '成功、共享中、SLA 合规（≥16px 或半粗）' },
  { name: '苔绿加深', en: 'Moss Strong', value: '#2E6B46', usage: '苔绿用于正文尺寸文字时的替代色' },
  { name: '赭石', en: 'Ochre', value: '#B4703C', usage: '告警、风险、配额紧张（≥16px 或半粗）' },
  { name: '赭石加深', en: 'Ochre Strong', value: '#8F5527', usage: '赭石用于正文尺寸文字时的替代色' },
]

/** 字号阶梯。 */
const typeScale = [
  { token: '--text-h1', size: '28px', weight: '600', tracking: '-0.02em', sample: '共享空间' },
  { token: '--text-h2', size: '22px', weight: '600', tracking: '-0.02em', sample: '最近文件' },
  { token: '--text-h3', size: '18px', weight: '600', tracking: '-0.01em', sample: '待办与动态' },
  { token: '--text-body', size: '15px', weight: '400', tracking: '0', sample: '把文件、笔记和共享放在同一个安静的地方' },
  { token: '--text-sm', size: '13px', weight: '400', tracking: '0', sample: '共享空间按团队授权，不混入私人文件' },
  { token: '--text-xs', size: '11px', weight: '400', tracking: '0.01em', sample: '2026-10-18 · 12.4 GB · #工作' },
]

/** 圆角 4 档。 */
const radii = [
  { name: '卡片', token: '--radius-card', value: '12px' },
  { name: '按钮', token: '--radius-control', value: '10px' },
  { name: '输入', token: '--radius-control', value: '10px' },
  { name: '标签', token: '--radius-pill', value: '100px' },
]

/** 间距 7 档（基准 4）。 */
const spaces = [
  { token: '--space-1', value: '4px' },
  { token: '--space-2', value: '8px' },
  { token: '--space-3', value: '12px' },
  { token: '--space-4', value: '16px' },
  { token: '--space-6', value: '24px' },
  { token: '--space-8', value: '32px' },
  { token: '--space-12', value: '48px' },
]

/** 断点三档。 */
const breakpoints = [
  {
    name: '移动',
    query: '@media (max-width: 639.98px)',
    layout: '单列；侧栏隐藏；底部 Tab 56px；抽屉改为全屏 sheet',
  },
  {
    name: '平板',
    query: '@media (min-width: 640px) and (max-width: 1023.98px)',
    layout: '双列；前台侧栏收敛为 64px 图标条；抽屉 320px',
  },
  {
    name: '桌面',
    query: '@media (min-width: 1024px)',
    layout: '前台 240 + 自适应 + 360 抽屉；后台 220 + 主区 + 420 面板',
  },
]

/** 组件样例用的 chip 数据。 */
const chips = [
  { label: '全部', count: 17, active: true },
  { label: '涉嫌侵权', count: 8, active: false },
  { label: '用户举报', count: 5, active: false },
  { label: '机器标记', count: 3, active: false },
]
</script>

<template>
  <div class="tokens-page">
    <header class="tokens-head">
      <div>
        <h1 class="tokens-title">设计令牌</h1>
        <p class="tokens-sub meta">中性档案色系 · 单一字族 · 等宽字标注元数据</p>
      </div>
      <button type="button" class="btn btn--ghost btn--sm" @click="theme.toggle()">
        <Icon :name="theme.iconName" :size="16" /><span>{{ theme.nextLabel }}</span>
      </button>
    </header>

    <section class="tokens-section">
      <h2 class="tokens-section__title">颜色 · 6 中性 + 2 信号（含加深变体）</h2>
      <p class="tokens-section__hint meta">色值只允许出现在 tokens.css；组件只引用语义别名</p>
      <div class="swatch-grid">
        <article v-for="color in tokenColors" :key="color.value" class="swatch">
          <div class="swatch__chip" :style="{ background: color.value }" aria-hidden="true"></div>
          <div class="swatch__body">
            <p class="swatch__name">{{ color.name }} <span class="swatch__en">{{ color.en }}</span></p>
            <p class="swatch__hex meta">{{ color.value }}</p>
            <p class="swatch__usage">{{ color.usage }}</p>
          </div>
        </article>
      </div>
    </section>

    <section class="tokens-section">
      <h2 class="tokens-section__title">字体 · 单一字族 + 等宽元数据</h2>
      <p class="tokens-section__hint meta">
        离线环境不加载任何字体文件：标题依次回退 Inter Tight → Inter → system-ui；元数据回退 JetBrains
        Mono → ui-monospace → Consolas
      </p>
      <div class="type-samples">
        <div class="type-sample">
          <p class="type-sample__label meta">
            标题 · Inter Tight Semibold · {{ typeScale[0].size }} / {{ typeScale[0].tracking }}
          </p>
          <p class="type-sample__display">共享空间</p>
          <p class="type-sample__sub">最近文件</p>
        </div>
        <div class="type-sample">
          <p class="type-sample__label meta">正文 · Inter Regular · {{ typeScale[3].size }} / 行高 1.55</p>
          <p class="type-sample__body">
            把文件、笔记和共享放在同一个安静的地方。同一个账号打通个人空间与团队协作，权限边界写在明处。
          </p>
        </div>
        <div class="type-sample">
          <p class="type-sample__label meta">元数据 · JetBrains Mono · {{ typeScale[5].size }}–13px</p>
          <p class="type-sample__meta meta">
            2026-10-18 · 17:04:12 · 12.4 GB · 1,286 条 · space.zhiyuan.dev/s/design-a7f3
          </p>
        </div>
      </div>
      <table class="table table--compact tokens-table">
        <thead>
          <tr><th>令牌</th><th>字号</th><th>字重</th><th>字距</th><th>样例</th></tr>
        </thead>
        <tbody>
          <tr v-for="row in typeScale" :key="row.token">
            <td class="mono">{{ row.token }}</td>
            <td class="mono">{{ row.size }}</td>
            <td class="mono">{{ row.weight }}</td>
            <td class="mono">{{ row.tracking }}</td>
            <td>{{ row.sample }}</td>
          </tr>
        </tbody>
      </table>
    </section>

    <section class="tokens-section tokens-grid-2">
      <div>
        <h2 class="tokens-section__title">圆角 · 4 档</h2>
        <div class="radius-list">
          <div v-for="item in radii" :key="item.name" class="radius-item">
            <div class="radius-item__box" :style="{ borderRadius: item.value }" aria-hidden="true"></div>
            <p class="radius-item__name">{{ item.name }}</p>
            <p class="radius-item__value meta">{{ item.value }} · {{ item.token }}</p>
          </div>
        </div>
      </div>
      <div>
        <h2 class="tokens-section__title">间距 · 基准 4</h2>
        <div class="space-list">
          <div v-for="item in spaces" :key="item.token" class="space-item">
            <span class="space-item__bar" :style="{ width: item.value }" aria-hidden="true"></span>
            <span class="space-item__label mono">{{ item.value }}</span>
            <span class="space-item__token meta">{{ item.token }}</span>
          </div>
        </div>
        <p class="tokens-section__hint meta">卡内 16 · 卡间 14–16 · 区块 24–32</p>
      </div>
    </section>

    <section class="tokens-section">
      <h2 class="tokens-section__title">断点 · 三档</h2>
      <div class="breakpoint-grid">
        <article v-for="item in breakpoints" :key="item.name" class="card breakpoint-card">
          <h3 class="card__title">{{ item.name }}</h3>
          <p class="breakpoint-card__query mono">{{ item.query }}</p>
          <p class="breakpoint-card__layout">{{ item.layout }}</p>
        </article>
      </div>
      <p class="tokens-section__hint meta">
        `?viewport=390` 会强制渲染移动布局（`.vp-mobile` 覆盖块），用于在桌面核对移动端。
      </p>
    </section>

    <section class="tokens-section">
      <h2 class="tokens-section__title">组件样例</h2>

      <div class="component-row">
        <div class="component-block">
          <p class="component-block__label meta">按钮 · 默认 / 悬停 / 禁用</p>
          <div class="component-block__row">
            <button type="button" class="btn btn--primary">上传文件</button>
            <button type="button" class="btn btn--ghost">新建文件夹</button>
            <button type="button" class="btn btn--danger">删除</button>
            <button type="button" class="btn btn--quiet">取消</button>
            <button type="button" class="btn btn--primary" disabled>已暂停上传</button>
          </div>
        </div>
        <div class="component-block">
          <p class="component-block__label meta">输入框 · 默认 / 聚焦 / 错误</p>
          <div class="component-block__column">
            <label class="field">
              <span class="field__label">邮箱或用户名</span>
              <input class="input" type="text" placeholder="lin@zhiyuan.dev" />
              <span class="field__hint">登录可用邮箱或用户名</span>
            </label>
            <label class="field">
              <span class="field__label">密码</span>
              <input class="input" type="password" value="demo-password" />
            </label>
            <label class="field field--error">
              <span class="field__label">提取码</span>
              <input class="input input--error" type="text" value="0000" />
              <span class="field__error">提取码不正确，还可尝试 4 次</span>
            </label>
          </div>
        </div>
      </div>

      <div class="component-row">
        <div class="component-block">
          <p class="component-block__label meta">徽章 · 角色与状态</p>
          <div class="component-block__row">
            <Badge text="所有者" tone="owner" />
            <Badge text="管理员" tone="ink" />
            <Badge text="编辑" tone="editor" />
            <Badge text="只读" tone="viewer" />
            <Badge text="生效中" tone="moss" />
            <Badge text="已停用" tone="muted" />
            <Badge text="高风险" tone="ochre" />
          </div>
        </div>
        <div class="component-block">
          <p class="component-block__label meta">chip · 单选筛选</p>
          <div class="component-block__row">
            <Chip
              v-for="chip in chips"
              :key="chip.label"
              :label="chip.label"
              :count="chip.count"
              :active="chip.active"
            />
          </div>
        </div>
      </div>

      <div class="component-row">
        <div class="component-block">
          <p class="component-block__label meta">进度条 · 正常 / 紧张 / 已满 / 回收站</p>
          <div class="component-block__column">
            <div class="quota-row">
              <span class="meta">12.4 / 20 GB · 62%</span>
              <ProgressBar :value="62" level="ok" />
            </div>
            <div class="quota-row">
              <span class="meta">19.0 / 20 GB · 95%</span>
              <ProgressBar :value="95" level="warn" />
            </div>
            <div class="quota-row">
              <span class="meta">20.0 / 20 GB · 100%</span>
              <ProgressBar :value="100" level="full" />
            </div>
            <div class="quota-row">
              <span class="meta">回收站 1.8 GB</span>
              <ProgressBar :value="9" level="trash" />
            </div>
          </div>
        </div>
        <div class="component-block">
          <p class="component-block__label meta">表格 / 元数据</p>
          <table class="table table--compact">
            <thead>
              <tr><th>名称</th><th>大小</th><th>状态</th></tr>
            </thead>
            <tbody>
              <tr>
                <td>首页_深色模式.png</td>
                <td class="mono">2.4 MB</td>
                <td><Badge text="共享中" tone="moss" /></td>
              </tr>
              <tr>
                <td>交互说明.docx</td>
                <td class="mono">480 KB</td>
                <td><Badge text="仅自己" tone="muted" /></td>
              </tr>
              <tr>
                <td>演示录屏.mp4</td>
                <td class="mono">96 MB</td>
                <td><Badge text="共享中" tone="moss" /></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="component-row">
        <div class="component-block">
          <p class="component-block__label meta">空态 · 三件套</p>
          <EmptyState title="这个文件夹还是空的" hint="上传文件或新建文件夹开始整理" icon="folder" />
        </div>
        <div class="component-block">
          <p class="component-block__label meta">提示条 · 成功 / 告警</p>
          <div class="flash-bar flash-bar--ok" role="status">
            <span class="flash-bar__text">已保存 · 刚刚</span>
          </div>
          <div class="flash-bar flash-bar--warn" role="alert">
            <span class="flash-bar__text">邮箱或密码不正确，还可尝试 4 次</span>
          </div>
          <p class="meta">
            占位说明层文案：演示版说明：升级容量 需接入 支付与开票系统，当前展示为占位逻辑。
          </p>
        </div>
      </div>
    </section>
  </div>
</template>
