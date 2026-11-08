/**
 * 后台岛屿：G1 周期切换与导出、G2 用户操作菜单（配额/禁用/重置密码/踢下线）。
 * 只读角色的按钮在服务端已 disabled，这里再做一次防御。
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

/* ---------------- G1 ---------------- */

function initDashboard(cfg) {
  const period = document.querySelector('[data-admin-period]');
  if (period) {
    period.addEventListener('change', () => {
      const url = new URL(window.location.href);
      url.searchParams.set('window', period.value);
      window.location.href = url.toString();
    });
  }

  document.querySelectorAll('[data-export-report]').forEach((button) => {
    button.addEventListener('click', () => {
      if (!cfg.canExport) {
        toast('仅超级管理员可导出');
        return;
      }
      if (window.ZS && window.ZS.showPlaceholder) {
        window.ZS.showPlaceholder('导出报表', '审计存储与报表中心');
      }
    });
  });

  document.querySelectorAll('[data-risk-modal]').forEach((row) => {
    row.addEventListener('click', () => {
      if (window.ZS && window.ZS.showPlaceholder) {
        window.ZS.showPlaceholder(`风险事件 · ${row.dataset.title}`, '风控引擎与处置工作流');
      }
    });
  });

  document.querySelectorAll('[data-queue-link]').forEach((row) => {
    row.addEventListener('click', () => {
      window.location.href = row.dataset.queueLink;
    });
  });
}

/* ---------------- G2 ---------------- */

function openUserMenu(button) {
  const userId = button.dataset.userMenu;
  const name = button.dataset.userName || '该用户';
  document.querySelectorAll('.row-menu').forEach((menu) => menu.remove());

  const menu = document.createElement('div');
  menu.className = 'popover row-menu';
  menu.innerHTML = [
    '<button type="button" class="popover__item" data-act="quota">调整配额</button>',
    '<button type="button" class="popover__item" data-act="toggle">禁用 / 启用</button>',
    '<button type="button" class="popover__item" data-act="reset">重置密码</button>',
    '<button type="button" class="popover__item" data-act="kick">踢下线</button>',
    '<button type="button" class="popover__item" data-act="detail">查看其内容</button>',
  ].join('');
  document.body.appendChild(menu);
  const rect = button.getBoundingClientRect();
  menu.style.position = 'absolute';
  menu.style.left = `${Math.max(8, rect.right - 180)}px`;
  menu.style.top = `${rect.bottom + window.scrollY + 6}px`;

  menu.addEventListener('click', async (event) => {
    const act = event.target.dataset.act;
    if (!act) return;
    menu.remove();

    if (act === 'quota') {
      const raw = window.prompt(`调整 ${name} 的配额（GB）`, '20');
      if (!raw) return;
      try {
        const data = await request(`/api/admin/users/${userId}`, {
          method: 'POST',
          body: JSON.stringify({ quota_gb: Number(raw) }),
        });
        toast(`${name} 配额已调整为 ${data.user.quota_gb} GB`);
        window.location.reload();
      } catch (error) {
        toast(error.message);
      }
      return;
    }

    if (act === 'toggle') {
      const enabled = window.confirm(`确认切换 ${name} 的启用状态？`);
      if (!enabled) return;
      try {
        const row = document.querySelector(`[data-user-row="${userId}"]`);
        const disabled = row && row.classList.contains('admin-user-row--disabled');
        await request(`/api/admin/users/${userId}`, {
          method: 'POST',
          body: JSON.stringify({ status: disabled ? 'active' : 'disabled' }),
        });
        toast(disabled ? `${name} 已启用` : `${name} 已禁用`);
        window.location.reload();
      } catch (error) {
        toast(error.message);
      }
      return;
    }

    if (act === 'reset') {
      try {
        const data = await request(`/api/admin/users/${userId}/reset-password`, { method: 'POST' });
        window.prompt('临时密码（仅展示一次，请复制）', data.temp_password);
      } catch (error) {
        toast(error.message);
      }
      return;
    }

    if (act === 'kick') {
      try {
        const data = await request(`/api/admin/users/${userId}/kick`, { method: 'POST' });
        toast(`已撤销 ${data.revoked} 个会话`);
      } catch (error) {
        toast(error.message);
      }
      return;
    }

    if (act === 'detail') {
      try {
        const data = await request(`/api/admin/users/${userId}/detail`);
        const lines = [
          `${data.display_name} · ${data.email}`,
          `配额 ${data.quota_text} · ${data.group}`,
          '最近登录：' + (data.logins.map((item) => `${item.time}${item.success ? '' : '（失败）'}`).join('、') || '无'),
          '占用前 5：' + (data.files.map((item) => `${item.name} ${item.size_text}`).join('；') || '无'),
        ];
        window.alert(lines.join('\n'));
      } catch (error) {
        toast(error.message);
      }
    }
  });

  window.setTimeout(() => {
    document.addEventListener('click', () => menu.remove(), { once: true });
  }, 0);
}

function initUsers(cfg) {
  document.querySelectorAll('[data-user-menu]').forEach((button) => {
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      if (!cfg.canWrite) {
        toast('只读角色不可修改用户');
        return;
      }
      openUserMenu(button);
    });
  });

  document.querySelectorAll('[data-new-user]').forEach((button) => {
    button.addEventListener('click', () => {
      if (window.ZS && window.ZS.showPlaceholder) {
        window.ZS.showPlaceholder('新建用户', '账号开通与邮件邀请服务');
      }
    });
  });
}

export function initAdmin(config = {}) {
  if (config.page === 'users') initUsers(config);
  else initDashboard(config);
}

export default initAdmin;
