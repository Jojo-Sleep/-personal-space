/**
 * 审核队列岛屿（G3/G5）：多选与批量条、理由码校验、决策提交、面板切换、
 * 媒体揭示、快捷键 A/R/E/↑（焦点在输入控件内时不触发）。
 *
 * 服务端已完成权限与状态校验，这里只做交互与即时反馈。
 */

const { showToast } = window.ZS || {};

function toast(message) {
  if (window.ZS && typeof window.ZS.showToast === 'function') {
    window.ZS.showToast(message);
    return;
  }
  window.alert(message);
}

async function request(url, options = {}) {
  const response = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (response.status === 401) {
    window.location.href = '/login';
    throw new Error('未登录');
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok || (body.code && body.code !== 'OK')) {
    const error = new Error(body.message || '操作失败');
    error.code = body.code;
    throw error;
  }
  return body.data || {};
}

function currentReason() {
  const select = document.querySelector('[data-reason-select]');
  return select ? select.value : '';
}

function currentNote() {
  const input = document.querySelector('[data-decision-note]');
  return input ? input.value.trim() : '';
}

function flagReasonMissing() {
  const field = document.querySelector('[data-reason-select]');
  if (!field) return;
  field.classList.add('input--error');
  field.focus();
  toast('请选择理由码后再提交');
  window.setTimeout(() => field.classList.remove('input--error'), 1600);
}

function inFormField(target) {
  if (!target) return false;
  const tag = (target.tagName || '').toLowerCase();
  return ['input', 'textarea', 'select'].includes(tag) || target.isContentEditable;
}

/* ---------------- 媒体揭示 ---------------- */

function initMedia() {
  document.querySelectorAll('[data-media-root]').forEach((root) => {
    const media = root.querySelector('[data-media-media]');
    const button = root.querySelector('[data-media-toggle]');
    if (!media || !button) return;
    button.addEventListener('click', () => {
      const revealed = root.dataset.revealed === 'true';
      root.dataset.revealed = revealed ? 'false' : 'true';
      media.classList.toggle('blurred', revealed);
      button.textContent = revealed ? '媒体默认模糊 · 点击揭示' : '隐藏';
    });
  });
}

/* ---------------- 多选与批量 ---------------- */

function initSelection() {
  const bar = document.querySelector('[data-batch-bar]');
  const counter = document.querySelector('[data-batch-count]');
  if (!bar) return;

  const checks = () => Array.from(document.querySelectorAll('[data-review-check]'));

  function refresh() {
    const selected = checks().filter((box) => box.checked);
    if (counter) counter.textContent = String(selected.length);
    bar.hidden = selected.length === 0;
    const hasReason = Boolean(currentReason());
    document.querySelectorAll('[data-batch-approve], [data-batch-delete]').forEach((button) => {
      button.disabled = !hasReason;
      button.title = hasReason ? '' : '请先选择理由码';
    });
    checks().forEach((box) => {
      const row = box.closest('[data-review-row]');
      if (row) row.classList.toggle('admin-review-row--checked', box.checked);
    });
  }

  checks().forEach((box) => box.addEventListener('change', refresh));
  const reason = document.querySelector('[data-reason-select]');
  if (reason) reason.addEventListener('change', refresh);
  refresh();

  document.querySelectorAll('[data-batch-approve], [data-batch-delete]').forEach((button) => {
    button.addEventListener('click', async () => {
      const action = button.hasAttribute('data-batch-approve') ? 'approve' : 'delete';
      const ids = checks().filter((box) => box.checked).map((box) => Number(box.dataset.reviewCheck));
      if (!ids.length) return;
      const reasonCode = currentReason();
      if (!reasonCode) {
        flagReasonMissing();
        return;
      }
      if (!window.confirm(`确认对已选 ${ids.length} 条执行「${action === 'approve' ? '批量通过' : '批量删除'}」？`)) return;
      button.disabled = true;
      try {
        const data = await request('/api/review/batch', {
          method: 'POST',
          body: JSON.stringify({ ids, action, reason_code: reasonCode }),
        });
        toast(`已处理 ${data.processed} 条 · 剩余 ${data.remaining} 条`);
        window.location.href = '/admin/review';
      } catch (error) {
        toast(error.message);
        button.disabled = false;
      }
    });
  });
}

/* ---------------- 决策 ---------------- */

function initDecision(cfg) {
  document.querySelectorAll('[data-decide]').forEach((button) => {
    button.addEventListener('click', async () => {
      const action = button.dataset.decide;
      if (action === 'delete' && !window.confirm('删除并通知会立即下架内容，确认继续？')) return;
      const reasonCode = currentReason();
      if (!reasonCode) {
        flagReasonMissing();
        return;
      }
      button.disabled = true;
      try {
        const data = await request(`/api/review/${cfg.currentId}/decide`, {
          method: 'POST',
          body: JSON.stringify({ action, reason_code: reasonCode, note: currentNote() }),
        });
        const row = document.querySelector(`[data-review-row="${cfg.currentId}"]`);
        if (row) {
          row.classList.add('is-removed');
          window.setTimeout(() => row.remove(), 220);
        }
        const sub = document.querySelector('.admin-page-head__sub');
        if (sub && data.remaining !== undefined) {
          sub.textContent = sub.textContent.replace(/待处理 \d+ 条/, `待处理 ${data.remaining} 条`);
        }
        toast(`已处理：${data.action_label} · ${data.reason_code}`);

        if (cfg.mobile) {
          goNextMobile(data.next_item_id);
        } else if (data.next_item_id) {
          window.setTimeout(() => {
            window.location.href = `/admin/review?queue=${cfg.queueKey}&item=${data.next_item_id}`;
          }, 320);
        } else {
          window.setTimeout(() => {
            window.location.href = `/admin/review?queue=${cfg.queueKey}`;
          }, 320);
        }
      } catch (error) {
        if (error.code === 'VALIDATION_ERROR') flagReasonMissing();
        else toast(error.message);
        button.disabled = false;
      }
    });
  });
}

function goNextMobile(nextId) {
  const posNode = document.querySelector('.mobile-review-head__pos');
  const current = Number((posNode && posNode.dataset.position) || 0);
  if (nextId) {
    window.location.href = `/admin/review/${nextId}`;
    return;
  }
  const card = document.querySelector('.mobile-review-card');
  if (card) {
    card.innerHTML =
      '<div class="mobile-done"><p class="mobile-done__title">本批已全部处理</p>' +
      '<a class="btn btn--primary" href="/admin/review">返回队列</a></div>';
  }
}

/* ---------------- 跳过 ---------------- */

function initSkip(cfg) {
  const button = document.querySelector('[data-skip]');
  if (!button) return;
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      const data = await request(`/api/review/${cfg.currentId}/skip`, { method: 'POST' });
      if (data.next_item_id) {
        window.location.href = cfg.mobile
          ? `/admin/review/${data.next_item_id}`
          : `/admin/review?queue=${cfg.queueKey}&item=${data.next_item_id}`;
        return;
      }
      toast('已跳过，队列中没有更多条目');
      button.disabled = false;
    } catch (error) {
      toast(error.message);
      button.disabled = false;
    }
  });
}

/* ---------------- 快捷键 ---------------- */

const HOTKEY_ACTIONS = { a: 'approve', r: 'delete', e: 'escalate' };

function initHotkeys(cfg) {
  if (!cfg.canDecide) return;
  document.addEventListener('keydown', (event) => {
    if (inFormField(event.target) || event.metaKey || event.ctrlKey || event.altKey) return;
    const key = (event.key || '').toLowerCase();

    if (key === 'arrowdown') {
      event.preventDefault();
      const next = document.querySelector('[data-skip]') || null;
      if (next) {
        next.click();
        return;
      }
      const link = document.querySelector('.admin-review-row--active')
        ? document.querySelectorAll('.admin-review-row a.admin-review-name')
        : null;
      const rows = Array.from(document.querySelectorAll('.admin-review-row a.admin-review-name'));
      const index = rows.findIndex((node) => node.closest('tr').classList.contains('admin-review-row--active'));
      const target = rows[index + 1] || rows[0];
      if (target) window.location.href = target.getAttribute('href');
      return;
    }

    const action = HOTKEY_ACTIONS[key];
    if (!action) return;
    const button = document.querySelector(`[data-decide="${action}"]`);
    if (button && !button.disabled) button.click();
  });
}

export function initReview(config = {}) {
  const cfg = { ...config };
  const panel = document.querySelector('[data-review-row][data-review-current]');
  if (panel) cfg.currentId = Number(panel.dataset.reviewCurrent);
  initMedia();
  initSelection();
  initDecision(cfg);
  initSkip(cfg);
  initHotkeys(cfg);
}

export default initReview;
