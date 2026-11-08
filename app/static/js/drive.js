/**
 * 文件管理器岛屿（D2/M2）：上传进度、新建文件夹、重命名/移动/删除（含撤销）、
 * 回收站还原/彻底删除、详情抽屉深链、拖拽上传、排序切换。
 *
 * 渐进增强：所有列表与抽屉都由服务端渲染，JS 失效时页面仍然可读可点。
 */

const { showToast, formatBytes } = window.ZS || {};

function humanSize(bytes) {
  if (window.ZS && typeof window.ZS.formatBytes === 'function') {
    return window.ZS.formatBytes(bytes);
  }
  return `${bytes} B`;
}

function toast(message, actionLabel, onAction) {
  if (window.ZS && typeof window.ZS.showToast === 'function') {
    window.ZS.showToast(message);
  }
  if (!actionLabel) return;
  const bar = document.createElement('div');
  bar.className = 'toast toast--action';
  bar.setAttribute('role', 'status');
  bar.innerHTML = `<span>${message}</span><button type="button" class="toast__action">${actionLabel}</button>`;
  document.body.appendChild(bar);
  const timer = window.setTimeout(() => bar.remove(), 5000);
  bar.querySelector('.toast__action').addEventListener('click', () => {
    window.clearTimeout(timer);
    bar.remove();
    onAction();
  });
}

async function api(url, options = {}) {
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

export function initDrive(config) {
  const cfg = config || {};
  const baseQs = cfg.baseQs || '';
  const listUrl = `${cfg.trashMode ? '/drive/trash' : '/drive'}?${baseQs}`;
  const panelUrl = (id) => `${cfg.trashMode ? '/drive/trash' : '/drive'}?${baseQs}panel=${id}`;
  const uploadInput = document.querySelector('[data-upload-input]');

  /* ---- 上传 ---- */
  function uploadOne(file) {
    if (file.size > cfg.maxUploadMb * 1024 * 1024) {
      showToast(`演示版单文件上限 ${cfg.maxUploadMb}MB`);
      return Promise.resolve();
    }
    const row = document.createElement('div');
    row.className = 'upload-row';
    row.innerHTML =
      '<span class="upload-row__name truncate"></span>' +
      '<span class="progress upload-row__bar"><span class="progress__fill" style="width:0%"></span></span>' +
      '<span class="upload-row__pct mono">0%</span>';
    row.querySelector('.upload-row__name').textContent = file.name;
    const host = document.querySelector('.drive-toolbar');
    if (host && host.parentNode) host.parentNode.insertBefore(row, host.nextSibling);

    const form = new FormData();
    form.append('file', file);
    form.append('owner_type', cfg.ownerType);
    form.append('owner_id', String(cfg.ownerId));
    if (cfg.folderId) form.append('parent_id', String(cfg.folderId));

    return new Promise((resolve) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/files/upload');
      xhr.upload.addEventListener('progress', (event) => {
        if (!event.lengthComputable) return;
        const pct = Math.round((event.loaded / event.total) * 100);
        row.querySelector('.progress__fill').style.width = `${pct}%`;
        row.querySelector('.upload-row__pct').textContent = `${pct}%`;
      });
      xhr.onload = () => {
        row.remove();
        if (xhr.status === 200) {
          showToast(`已上传 ${file.name}`);
          window.location.reload();
        } else {
          let message = '上传失败 · 重试';
          try {
            message = JSON.parse(xhr.responseText).message || message;
          } catch (error) {
            /* 忽略解析失败 */
          }
          showToast(message);
        }
        resolve();
      };
      xhr.onerror = () => {
        row.remove();
        showToast('上传失败 · 重试');
        resolve();
      };
      xhr.send(form);
    });
  }

  document.querySelectorAll('[data-upload-trigger]').forEach((button) => {
    button.addEventListener('click', () => uploadInput && uploadInput.click());
  });
  if (uploadInput) {
    uploadInput.addEventListener('change', async () => {
      const files = Array.from(uploadInput.files || []);
      for (const file of files) {
        await uploadOne(file);
      }
      uploadInput.value = '';
    });
  }

  /* ---- 拖拽上传 ---- */
  const dropzone = document.querySelector('[data-dropzone]');
  if (dropzone && cfg.canUpload) {
    let depth = 0;
    const show = () => {
      dropzone.hidden = false;
    };
    const hide = () => {
      dropzone.hidden = true;
      depth = 0;
    };
    document.addEventListener('dragenter', (event) => {
      if (!event.dataTransfer || !event.dataTransfer.types.includes('Files')) return;
      depth += 1;
      show();
    });
    document.addEventListener('dragover', (event) => {
      if (dropzone.hidden) return;
      event.preventDefault();
    });
    document.addEventListener('dragleave', () => {
      depth -= 1;
      if (depth <= 0) hide();
    });
    document.addEventListener('drop', async (event) => {
      if (!event.dataTransfer || !event.dataTransfer.files.length) return;
      event.preventDefault();
      const files = Array.from(event.dataTransfer.files);
      hide();
      for (const file of files) {
        await uploadOne(file);
      }
    });
  }

  /* ---- 新建文件夹 ---- */
  document.querySelectorAll('[data-new-folder]').forEach((button) => {
    button.addEventListener('click', async () => {
      const name = window.prompt('新建文件夹名称', '新建文件夹');
      if (!name) return;
      try {
        await api('/api/folders', {
          method: 'POST',
          body: JSON.stringify({
            owner_type: cfg.ownerType,
            owner_id: cfg.ownerId,
            parent_id: cfg.folderId,
            name,
          }),
        });
        window.location.reload();
      } catch (error) {
        showToast(error.message);
      }
    });
  });

  /* ---- 行内更多操作 ---- */
  function openRowMenu(button) {
    const nodeId = button.dataset.rowMore;
    document.querySelectorAll('.row-menu').forEach((menu) => menu.remove());
    const menu = document.createElement('div');
    menu.className = 'popover row-menu';
    menu.innerHTML =
      '<button type="button" class="popover__item" data-act="rename">重命名</button>' +
      '<button type="button" class="popover__item" data-act="delete">删除</button>';
    document.body.appendChild(menu);
    const rect = button.getBoundingClientRect();
    menu.style.left = `${Math.max(8, rect.right - 160)}px`;
    menu.style.top = `${rect.bottom + window.scrollY + 6}px`;
    menu.style.position = 'absolute';

    menu.addEventListener('click', async (event) => {
      const act = event.target.dataset.act;
      if (!act) return;
      menu.remove();
      if (act === 'rename') {
        const name = window.prompt('重命名', '');
        if (!name) return;
        try {
          await api(`/api/files/${nodeId}`, {
            method: 'POST',
            body: JSON.stringify({ action: 'rename', name }),
          });
          window.location.reload();
        } catch (error) {
          showToast(error.message);
        }
        return;
      }
      if (act === 'delete') {
        try {
          await api(`/api/files/${nodeId}`, { method: 'DELETE' });
          toast('已移入回收站', '撤销', async () => {
            try {
              await api(`/api/files/${nodeId}/restore`, { method: 'POST' });
              window.location.reload();
            } catch (error) {
              showToast(error.message);
            }
          });
          const row = document.querySelector(`tr[data-file-open="${nodeId}"]`);
          if (row) {
            row.classList.add('is-removed');
            window.setTimeout(() => row.remove(), 400);
          }
        } catch (error) {
          showToast(error.message);
        }
      }
    });
    window.setTimeout(() => {
      document.addEventListener('click', () => menu.remove(), { once: true });
    }, 0);
  }

  document.querySelectorAll('[data-row-more]').forEach((button) => {
    button.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      openRowMenu(button);
    });
  });

  /* ---- 回收站：还原 / 彻底删除 / 清空 ---- */
  document.querySelectorAll('[data-restore]').forEach((button) => {
    button.addEventListener('click', async (event) => {
      event.stopPropagation();
      try {
        await api(`/api/files/${button.dataset.restore}/restore`, { method: 'POST' });
        showToast('已还原');
        window.location.reload();
      } catch (error) {
        showToast(error.message);
      }
    });
  });

  document.querySelectorAll('[data-purge]').forEach((button) => {
    button.addEventListener('click', async (event) => {
      event.stopPropagation();
      if (!window.confirm('彻底删除后不可恢复，且会释放配额，确认继续？')) return;
      try {
        const data = await api(`/api/files/${button.dataset.purge}/purge`, { method: 'DELETE' });
        showToast(`已彻底删除 · 释放 ${humanSize(data.freed_bytes || 0)}`);
        window.location.reload();
      } catch (error) {
        showToast(error.message);
      }
    });
  });

  const emptyButton = document.querySelector('[data-trash-empty]');
  if (emptyButton) {
    emptyButton.addEventListener('click', async () => {
      if (!window.confirm('清空回收站会彻底删除全部文件并释放配额，确认继续？')) return;
      try {
        const data = await api('/api/files/trash/empty', {
          method: 'POST',
          body: JSON.stringify({ owner_type: cfg.ownerType, owner_id: cfg.ownerId }),
        });
        showToast(`已清空 · 释放 ${humanSize(data.freed_bytes || 0)}`);
        window.location.reload();
      } catch (error) {
        showToast(error.message);
      }
    });
  }

  /* ---- 详情抽屉：行点击深链 + Esc 关闭 ---- */
  document.querySelectorAll('[data-file-open]').forEach((row) => {
    row.addEventListener('click', (event) => {
      if (event.target.closest('button') || event.target.closest('a')) return;
      window.location.href = panelUrl(row.dataset.fileOpen);
    });
  });

  const drawer = document.querySelector('[data-drawer]');
  if (drawer) {
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') window.location.href = listUrl;
    });
    const overlay = document.querySelector('[data-drawer-overlay]');
    if (overlay) overlay.addEventListener('click', () => {
      window.location.href = listUrl;
    });
  }

  /* ---- 排序 ---- */
  const sortSelect = document.querySelector('[data-sort-select]');
  if (sortSelect) {
    sortSelect.addEventListener('change', () => {
      const url = new URL(window.location.href);
      url.searchParams.set('sort', sortSelect.value);
      window.location.href = url.toString();
    });
  }
}

export default initDrive;
