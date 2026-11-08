/**
 * 应用壳脚本（无打包、无 CDN）：主题切换、格式化工具、下拉菜单、粘性表头、
 * 占位说明层、flash 自动消失、Ctrl/Cmd+K 聚焦搜索。
 *
 * 全部能力挂在 window.ZS 上，供各页面的岛屿脚本（drive/notes/review/admin/share）复用。
 * JS 失效时页面仍是完整可读的 SSR 页面 —— 这里只做渐进增强。
 */

const THEME_COOKIE = 'zs_theme';
const THEME_MAX_AGE = 60 * 60 * 24 * 365;
const FLASH_AUTO_HIDE_MS = 6000;
const PLACEHOLDER_TEMPLATE = (feature, dep) =>
  `演示版说明：${feature} 需接入 ${dep}，当前展示为占位逻辑。`;

/* ---------------- 通用工具 ---------------- */

/** 逗号千分位。 */
export function formatNumber(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return '0';
  return num.toLocaleString('en-US');
}

/** 字节数 → 12.4 GB / 480 KB。 */
export function formatBytes(bytes) {
  const size = Number(bytes);
  if (!Number.isFinite(size) || size <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = size;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  const text = value >= 10 || index === 0 ? Math.round(value) : value.toFixed(1);
  return `${text} ${units[index]}`;
}

/** 秒数 → 12 分钟前 / 3 小时前 / 2 天前。 */
export function relativeTime(input, now = Date.now()) {
  if (!input) return '—';
  const target = input instanceof Date ? input.getTime() : Date.parse(input);
  if (Number.isNaN(target)) return String(input);
  const seconds = Math.max(0, Math.floor((now - target) / 1000));
  if (seconds < 60) return '刚刚';
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`;
  const days = Math.floor(seconds / 86400);
  if (days < 30) return `${days} 天前`;
  return new Date(target).toLocaleDateString('zh-CN');
}

/** 极简 HTML 转义，岛屿脚本拼字符串时使用。 */
export function escapeHtml(text) {
  return String(text ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/* ---------------- 主题 ---------------- */

function readCookie(name) {
  const match = document.cookie.match(new RegExp(`(?:^|;\\s*)${name}=([^;]+)`));
  return match ? decodeURIComponent(match[1]) : null;
}

function writeCookie(name, value, maxAge = THEME_MAX_AGE) {
  document.cookie = `${name}=${encodeURIComponent(value)}; path=/; max-age=${maxAge}; samesite=lax`;
}

function currentTheme() {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

function applyTheme(theme, persist = true) {
  const next = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.dataset.theme = next;
  document.querySelectorAll('[data-theme-label]').forEach((node) => {
    node.textContent = next === 'dark' ? '切换到浅色' : '切换到深色';
  });
  document.querySelectorAll('[data-theme-toggle]').forEach((node) => {
    node.setAttribute('aria-pressed', next === 'dark' ? 'true' : 'false');
  });
  if (persist) {
    writeCookie(THEME_COOKIE, next);
    // 同步服务端兜底（失败不影响本地已生效的主题）
    fetch('/api/prefs/theme', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ theme: next }),
    }).catch(() => undefined);
  }
}

export function initTheme() {
  const cookieTheme = readCookie(THEME_COOKIE);
  if (cookieTheme === 'dark' || cookieTheme === 'light') {
    applyTheme(cookieTheme, false);
  } else {
    applyTheme(currentTheme(), false);
  }
  document.querySelectorAll('[data-theme-toggle]').forEach((button) => {
    button.addEventListener('click', () => {
      applyTheme(currentTheme() === 'dark' ? 'light' : 'dark');
    });
  });
}

/* ---------------- 占位说明层 ---------------- */

let placeholderTrigger = null;

export function showPlaceholder(feature, dependency) {
  const layer = document.querySelector('[data-placeholder-layer]');
  if (!layer) return;
  const name = feature || '该功能';
  const dep = dependency || '对应的外部服务';
  const title = layer.querySelector('[data-placeholder-title]');
  const text = layer.querySelector('[data-placeholder-text]');
  if (title) title.textContent = `${name} · 演示版说明`;
  if (text) text.textContent = PLACEHOLDER_TEMPLATE(name, dep);
  layer.hidden = false;
  document.body.style.overflow = 'hidden';
  placeholderTrigger = document.activeElement;
  const closer = layer.querySelector('[data-placeholder-close]');
  if (closer) closer.focus();
  fetch('/api/placeholder', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ feature: name, dependency: dep }),
  }).catch(() => undefined);
}

export function closePlaceholder() {
  const layer = document.querySelector('[data-placeholder-layer]');
  if (!layer) return;
  layer.hidden = true;
  document.body.style.overflow = '';
  if (placeholderTrigger && typeof placeholderTrigger.focus === 'function') {
    placeholderTrigger.focus();
  }
  placeholderTrigger = null;
}

export function initPlaceholder() {
  const layer = document.querySelector('[data-placeholder-layer]');
  if (!layer) return;
  layer.querySelectorAll('[data-placeholder-close]').forEach((button) => {
    button.addEventListener('click', closePlaceholder);
  });
  layer.addEventListener('click', (event) => {
    if (event.target === layer) closePlaceholder();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !layer.hidden) closePlaceholder();
  });
  document.querySelectorAll('[data-placeholder]').forEach((node) => {
    node.addEventListener('click', (event) => {
      event.preventDefault();
      showPlaceholder(node.dataset.feature, node.dataset.dep);
    });
  });
}

/* ---------------- 下拉菜单 ---------------- */

export function initDropdowns() {
  document.querySelectorAll('[data-dropdown]').forEach((root) => {
    const trigger = root.querySelector('[data-dropdown-trigger]');
    const menu = root.querySelector('[data-dropdown-menu]');
    if (!trigger || !menu) return;
    menu.hidden = true;
    trigger.addEventListener('click', (event) => {
      event.stopPropagation();
      const willOpen = menu.hidden;
      document.querySelectorAll('[data-dropdown-menu]').forEach((other) => {
        other.hidden = true;
      });
      menu.hidden = !willOpen;
      trigger.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    });
  });
  document.addEventListener('click', () => {
    document.querySelectorAll('[data-dropdown-menu]').forEach((menu) => {
      menu.hidden = true;
    });
    document.querySelectorAll('[data-dropdown-trigger]').forEach((trigger) => {
      trigger.setAttribute('aria-expanded', 'false');
    });
  });
}

/* ---------------- 粘性表头 ---------------- */

export function initStickyHeaders() {
  const headers = document.querySelectorAll('[data-sticky-head]');
  if (!headers.length) return;
  const onScroll = () => {
    const scrolled = window.scrollY > 8;
    headers.forEach((node) => node.classList.toggle('is-stuck', scrolled));
  };
  window.addEventListener('scroll', onScroll, { passive: true });
  onScroll();
}

/* ---------------- flash ---------------- */

export function initFlash() {
  const bars = document.querySelectorAll('[data-flash]');
  bars.forEach((bar) => {
    const close = bar.querySelector('[data-flash-close]');
    if (close) {
      close.addEventListener('click', () => bar.remove());
    }
    window.setTimeout(() => {
      bar.style.transition = 'opacity 200ms ease';
      bar.style.opacity = '0';
      window.setTimeout(() => bar.remove(), 220);
    }, FLASH_AUTO_HIDE_MS);
  });
  // 提示条已展示过，清理地址栏参数避免刷新重复出现
  const url = new URL(window.location.href);
  if (url.searchParams.has('flash')) {
    url.searchParams.delete('flash');
    url.searchParams.delete('kind');
    window.history.replaceState({}, '', url.toString());
  }
}

/* ---------------- 全局搜索（Ctrl/Cmd+K + 下拉结果） ---------------- */

const SEARCH_DEBOUNCE_MS = 250;

function renderSearchResults(root, payload) {
  const box = root.querySelector('[data-search-results]');
  if (!box) return;
  const keyword = payload.q || '';
  const groups = [];

  if (payload.files?.length) {
    groups.push(
      `<p class="search-results__title">文件</p>` +
        payload.files
          .map(
            (item) =>
              `<a class="search-results__item" href="${escapeHtml(item.href)}">` +
              `<span class="search-results__icon">◆</span>` +
              `<span class="truncate">${escapeHtml(item.name)}</span>` +
              `<span class="search-results__meta">${escapeHtml(item.meta)}</span></a>`
          )
          .join('')
    );
  }
  if (payload.notes?.length) {
    groups.push(
      `<p class="search-results__title">笔记</p>` +
        payload.notes
          .map(
            (item) =>
              `<a class="search-results__item" href="${escapeHtml(item.href)}">` +
              `<span class="search-results__icon">✎</span>` +
              `<span class="truncate">${escapeHtml(item.title)}</span></a>` +
              `<p class="search-results__snippet">${escapeHtml(item.snippet)}</p>`
          )
          .join('')
    );
  }
  if (payload.tags?.length) {
    groups.push(
      `<p class="search-results__title">标签</p>` +
        payload.tags
          .map(
            (tag) =>
              `<a class="search-results__item" href="/notes?tag=${encodeURIComponent(tag)}">` +
              `<span class="search-results__icon">#</span>` +
              `<span>${escapeHtml(tag)}</span></a>`
          )
          .join('')
    );
  }

  box.innerHTML = groups.length
    ? groups.join('')
    : `<p class="search-results__empty">没有匹配「${escapeHtml(keyword)}」的内容</p>`;
  box.hidden = false;
}

export function initGlobalSearch() {
  // Ctrl/Cmd + K 聚焦
  document.addEventListener('keydown', (event) => {
    const isK = event.key === 'k' || event.key === 'K';
    if (!isK || !(event.metaKey || event.ctrlKey)) return;
    const input = document.querySelector('[data-global-search]');
    if (!input) return;
    event.preventDefault();
    input.focus();
    if (typeof input.select === 'function') input.select();
  });

  const root = document.querySelector('[data-search-root]');
  if (!root) return;
  const input = root.querySelector('[data-global-search]');
  const box = root.querySelector('[data-search-results]');
  if (!input || !box) return;

  let timer = 0;
  let lastQuery = '';

  input.addEventListener('input', () => {
    const keyword = input.value.trim();
    window.clearTimeout(timer);
    if (!keyword) {
      box.hidden = true;
      box.innerHTML = '';
      lastQuery = '';
      return;
    }
    timer = window.setTimeout(async () => {
      lastQuery = keyword;
      try {
        const resp = await fetch(`/api/search?q=${encodeURIComponent(keyword)}`);
        const body = await resp.json();
        if (body.code === 'UNAUTHORIZED') {
          window.location.href = '/login';
          return;
        }
        if (keyword !== lastQuery) return;
        renderSearchResults(root, body.data || {});
      } catch (error) {
        box.hidden = true;
      }
    }, SEARCH_DEBOUNCE_MS);
  });

  document.addEventListener('click', (event) => {
    if (!root.contains(event.target)) box.hidden = true;
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') box.hidden = true;
  });
}

/* ---------------- 待办勾选（D1） ---------------- */

export function showToast(message, timeout = 2400) {
  const toast = document.createElement('div');
  toast.className = 'toast';
  toast.setAttribute('role', 'status');
  toast.textContent = message;
  document.body.appendChild(toast);
  window.setTimeout(() => toast.remove(), timeout);
}

export function initTodos() {
  document.querySelectorAll('[data-todo-toggle]').forEach((input) => {
    input.addEventListener('change', async () => {
      const id = input.dataset.todoId;
      const item = input.closest('[data-todo-item]');
      const done = input.checked;
      item?.classList.toggle('todo--done', done);

      try {
        const resp = await fetch(`/api/todos/${id}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ done }),
        });
        const body = await resp.json();
        if (body.code === 'UNAUTHORIZED') {
          window.location.href = '/login';
          return;
        }
        if (!resp.ok) throw new Error(body.message || '保存失败');
        const progress = body.data?.progress;
        const label = document.querySelector('[data-todo-progress]');
        if (progress && label) {
          label.textContent = `${progress.done}/${progress.total}`;
        }
      } catch (error) {
        input.checked = !done;
        item?.classList.toggle('todo--done', !done);
        showToast(`保存失败 · ${error.message}`);
      }
    });
  });
}

/* ---------------- 登录页：密码可见性 + 人机验证锁 ---------------- */

export function initEyeToggle() {
  document.querySelectorAll('[data-eye-toggle]').forEach((button) => {
    button.addEventListener('click', () => {
      const row = button.closest('.field__row');
      const input = row ? row.querySelector('input') : null;
      if (!input) return;
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      button.setAttribute('aria-label', show ? '隐藏密码' : '显示密码');
      input.focus();
    });
  });
}

export function initLoginLock() {
  const button = document.querySelector('[data-login-submit][data-lock-seconds]');
  if (!button) return;
  const label = button.querySelector('[data-login-label]');
  let remain = Number(button.dataset.lockSeconds) || 3;
  button.disabled = true;
  const tick = () => {
    remain -= 1;
    if (label) {
      label.textContent = remain > 0 ? `请完成人机验证… ${remain}s` : '登录';
    }
    if (remain <= 0) {
      window.clearInterval(timer);
      button.disabled = false;
      button.removeAttribute('data-lock-seconds');
    }
  };
  if (label) label.textContent = `请完成人机验证… ${remain}s`;
  const timer = window.setInterval(tick, 1000);
}

/* ---------------- 引导 ---------------- */

export function boot() {
  initTheme();
  initPlaceholder();
  initDropdowns();
  initStickyHeaders();
  initFlash();
  initGlobalSearch();
  initTodos();
  initEyeToggle();
  initLoginLock();
}

window.ZS = {
  formatNumber,
  formatBytes,
  relativeTime,
  escapeHtml,
  showPlaceholder,
  closePlaceholder,
  showToast,
  applyTheme,
  currentTheme,
  boot,
};

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', boot);
} else {
  boot();
}
