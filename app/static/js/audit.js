/**
 * G4 审计日志岛屿：行展开（before / after + 哈希）与全链校验。
 *
 * 约定：本文件不写业务数字，全部文案由模板渲染；这里只做交互与状态展示。
 * `window.ZS` 由 shell.js 提供（showToast / fetch 封装），缺失时安全降级。
 */

const ZS_FALLBACK = {
  showToast(message) {
    // 极简降级：无法接入外壳时用 alert，避免交互静默失败
    if (typeof window !== 'undefined' && typeof window.alert === 'function') {
      window.alert(message);
    }
  },
};

function helper() {
  return (typeof window !== 'undefined' && window.ZS) || ZS_FALLBACK;
}

/**
 * 切换一行的展开状态（同时同步 aria-expanded）。
 *
 * @param {HTMLTableRowElement} row 触发行
 * @returns {void}
 */
function toggleRow(row) {
  const seq = row.getAttribute('data-audit-row');
  const detail = document.querySelector(`[data-audit-detail="${seq}"]`);
  if (!detail) {
    return;
  }
  const expanded = row.getAttribute('aria-expanded') === 'true';
  row.setAttribute('aria-expanded', expanded ? 'false' : 'true');
  row.classList.toggle('is-expanded', !expanded);
  detail.hidden = expanded;
}

/**
 * 校验全链：调 `/api/admin/audit/verify`，把结果写回完整性卡。
 *
 * @param {HTMLButtonElement} button 触发按钮
 * @param {HTMLElement} result 结果文本容器
 * @param {HTMLElement | null} badge 徽章
 * @returns {Promise<void>}
 */
async function verifyChain(button, result, badge) {
  const zs = helper();
  const original = result.textContent;
  button.disabled = true;
  result.textContent = '校验中 · 正在从 seq=1 重算哈希…';
  try {
    const response = await fetch('/api/admin/audit/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    const payload = await response.json();
    if (!response.ok) {
      result.textContent = `校验失败 · ${payload.message || '服务不可用'}`;
      zs.showToast(payload.message || '校验失败');
      return;
    }
    const data = payload.data || {};
    if (data.ok) {
      result.textContent = `校验通过 · 共 ${data.count} 条记录，prev_hash 衔接完整，无断裂`;
      if (badge) {
        badge.textContent = `哈希链完整 · ${data.count} 条`;
        badge.className = 'badge badge--moss';
      }
      zs.showToast('哈希链校验通过');
    } else {
      result.textContent = `校验失败 · 第 ${data.broken_seq} 条哈希断裂`;
      if (badge) {
        badge.textContent = `哈希链断裂 @ ${data.broken_seq}`;
        badge.className = 'badge badge--ochre';
      }
      zs.showToast(`哈希链在第 ${data.broken_seq} 条断裂`);
    }
  } catch (error) {
    result.textContent = original;
    zs.showToast('校验请求失败，请稍后重试');
  } finally {
    button.disabled = false;
  }
}

/**
 * 页面入口。
 *
 * @param {{canVerify?: boolean}} [options] 页面上可用的能力
 * @returns {void}
 */
export function initAudit(options = {}) {
  const { canVerify = false } = options;

  document.querySelectorAll('[data-audit-row]').forEach((row) => {
    row.addEventListener('click', () => toggleRow(row));
    row.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        toggleRow(row);
      }
    });
  });

  document.querySelectorAll('[data-audit-export]').forEach((node) => {
    const disabled = node.tagName === 'BUTTON' && node.hasAttribute('disabled');
    if (disabled) {
      node.addEventListener('click', () => {
        helper().showToast('仅超级管理员可导出，当前角色为只读审计员');
      });
    }
  });

  const verifyButton = document.querySelector('[data-verify-chain]');
  const verifyResult = document.querySelector('[data-verify-result]');
  const verifyBadge = document.querySelector('[data-verify-badge]');
  if (canVerify && verifyButton && verifyResult) {
    verifyButton.addEventListener('click', () => {
      verifyChain(verifyButton, verifyResult, verifyBadge);
    });
  }
}
