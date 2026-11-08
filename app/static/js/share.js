/**
 * 共享空间与公开分享页脚本。
 *
 * initSpaces：成员角色变更、移除成员、邀请（占位）、链接停用/启用、复制短链。
 * initShare：提取码输入体验、投递箱选择文件与提交反馈。
 *
 * 服务端已渲染全部内容，这里只做「少刷一次页」的增强。
 */

const { showToast, showPlaceholder } = window.ZS || {};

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
    throw new Error(body.message || '操作失败');
  }
  return body.data || {};
}

/* ---------------- 复制短链 ---------------- */

function bindCopy(root = document) {
  root.querySelectorAll('[data-copy]').forEach((button) => {
    button.addEventListener('click', async () => {
      const text = button.dataset.copy || '';
      const original = button.textContent;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
        } else {
          const helper = document.createElement('textarea');
          helper.value = text;
          document.body.appendChild(helper);
          helper.select();
          document.execCommand('copy');
          helper.remove();
        }
        button.textContent = '已复制';
        window.setTimeout(() => {
          button.textContent = original;
        }, 1500);
      } catch (error) {
        toast('复制失败，请手动选中链接');
        window.getSelection().selectAllChildren(button.parentElement);
      }
    });
  });
}

/* ---------------- 共享空间（D4） ---------------- */

const ROLE_LABELS = { owner: '所有者', admin: '管理员', editor: '编辑', viewer: '只读' };

export function initSpaces(config) {
  const cfg = config || {};
  bindCopy();

  // 角色变更
  document.querySelectorAll('[data-member-role]').forEach((select) => {
    select.addEventListener('change', async () => {
      const spaceId = select.dataset.spaceId;
      const userId = select.dataset.userId;
      const name = select.dataset.userName || '成员';
      const role = select.value;
      select.disabled = true;
      try {
        const data = await request(`/api/spaces/${spaceId}/members/${userId}`, {
          method: 'POST',
          body: JSON.stringify({ role }),
        });
        select.className = `role-select role-select--${role}`;
        toast(`${name} 已改为 ${data.badge.label}`);
        const hint = document.querySelector('[data-member-hint]');
        if (hint) hint.textContent = `${name} 已改为 ${data.badge.label}`;
      } catch (error) {
        toast(error.message);
      } finally {
        select.disabled = false;
      }
    });
  });

  // 移除成员
  document.querySelectorAll('[data-member-remove]').forEach((button) => {
    button.addEventListener('click', async () => {
      const name = button.dataset.userName || '该成员';
      const spaceId = button.dataset.spaceId;
      const userId = button.dataset.userId;
      if (!window.confirm(`移除 ${name}？其上传的文件将保留在空间中。`)) return;
      try {
        const data = await request(`/api/spaces/${spaceId}/members/${userId}`, {
          method: 'DELETE',
        });
        const row = document.querySelector(`[data-member-row="${userId}"]`);
        row?.classList.add('is-removed');
        window.setTimeout(() => row?.remove(), 260);
        toast(`${name} 已移出空间 · 剩余 ${data.member_count} 人`);
      } catch (error) {
        toast(error.message);
      }
    });
  });

  // 邀请 / 添加成员（占位）
  document.querySelectorAll('[data-invite]').forEach((button) => {
    button.addEventListener('click', async () => {
      try {
        const data = await request(`/api/spaces/${button.dataset.spaceId}/invite`, {
          method: 'POST',
          body: '{}',
        });
        if (window.ZS && window.ZS.showPlaceholder) {
          window.ZS.showPlaceholder('邀请成员', '团队目录与邀请邮件服务');
        } else {
          toast(data.invite_url);
        }
      } catch (error) {
        toast(error.message);
      }
    });
  });

  // 链接停用 / 启用
  document.querySelectorAll('[data-link-disable], [data-link-enable]').forEach((button) => {
    button.addEventListener('click', async () => {
      const isDisable = button.hasAttribute('data-link-disable');
      const shareId = isDisable ? button.dataset.linkDisable : button.dataset.linkEnable;
      try {
        const data = await request(`/api/shares/${shareId}/status`, {
          method: 'POST',
          body: JSON.stringify({ status: isDisable ? 'disabled' : 'active' }),
        });
        const card = document.querySelector(`[data-link-card="${shareId}"]`);
        if (card) {
          card.classList.toggle('link-card--disabled', isDisable);
          const badgeNode = card.querySelector('[data-link-status]');
          if (badgeNode) {
            badgeNode.textContent = data.status_text;
            badgeNode.className = `badge badge--${data.status === 'active' ? 'moss' : 'muted'}`;
          }
          button.replaceWith(
            buildToggle(shareId, data.status === 'active', button.className)
          );
          initSpaces(cfg); // 重新绑定新按钮
        }
        toast(isDisable ? '链接已停用' : '链接已启用');
      } catch (error) {
        toast(error.message);
      }
    });
  });
}

function buildToggle(shareId, isActive, className) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = className || 'btn btn--quiet btn--sm';
  button.textContent = isActive ? '停用' : '启用';
  if (isActive) {
    button.dataset.linkDisable = shareId;
  } else {
    button.dataset.linkEnable = shareId;
  }
  return button;
}

/* ---------------- 公开分享页 ---------------- */

export function initShare(config) {
  const cfg = config || {};
  bindCopy();

  // 提取码：自动聚焦 + 只留数字
  const codeInput = document.querySelector('[data-share-code-input]');
  if (codeInput) {
    codeInput.focus();
    codeInput.addEventListener('input', () => {
      codeInput.value = codeInput.value.replace(/[^\d]/g, '').slice(0, 8);
    });
  }

  // 投递箱：选择文件后回显
  const fileInput = document.querySelector('[data-share-file]');
  const picked = document.querySelector('[data-share-picked]');
  if (fileInput && picked) {
    fileInput.addEventListener('change', () => {
      const file = fileInput.files && fileInput.files[0];
      picked.textContent = file ? `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)} MB` : '未选择文件';
    });
  }

  // 拖拽到投递框
  const drop = document.querySelector('.share-drop');
  if (drop && fileInput) {
    drop.addEventListener('dragover', (event) => {
      event.preventDefault();
      drop.classList.add('share-drop--over');
    });
    drop.addEventListener('dragleave', () => drop.classList.remove('share-drop--over'));
    drop.addEventListener('drop', (event) => {
      event.preventDefault();
      drop.classList.remove('share-drop--over');
      if (event.dataTransfer && event.dataTransfer.files.length) {
        fileInput.files = event.dataTransfer.files;
        fileInput.dispatchEvent(new Event('change'));
      }
    });
  }

  // 提交中给出反馈
  document.querySelectorAll('[data-share-deliver]').forEach((form) => {
    form.addEventListener('submit', () => {
      const button = form.querySelector('button[type="submit"]');
      if (button) {
        button.disabled = true;
        button.textContent = '正在上传…';
      }
    });
  });
}

export default initSpaces;
