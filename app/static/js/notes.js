/**
 * 笔记编辑器岛屿（D3/M3）：1s 防抖自动保存、Ctrl/Cmd+S 立即保存、
 * 待办勾选写库、新建 / 删除、搜索防抖、移动端列表↔编辑器切换。
 *
 * 编辑区是 contenteditable 的**渲染结果**，保存前用 htmlToMarkdown 还原 Markdown，
 * 这样「写得进」与「渲染 H1/待办/代码块」可以同时成立。
 */

const SAVE_DEBOUNCE_MS = 1000;
const SEARCH_DEBOUNCE_MS = 300;

function statusNode() {
  return document.querySelector('[data-note-status]');
}

function setStatus(text, tone = '') {
  const node = statusNode();
  if (!node) return;
  node.textContent = text;
  node.dataset.tone = tone;
}

function escapeMd(text) {
  return (text || '').replace(/\u00a0/g, ' ').trim();
}

/** 把渲染后的 DOM 还原成 Markdown（覆盖 H1-H3 / 段落 / 待办 / 代码块 / 引用 / 分割线）。 */
export function htmlToMarkdown(root) {
  if (!root) return '';
  const blocks = [];

  const inlineText = (node) => {
    // 保留 **加粗**、`代码` 的轻量标记；其余取纯文本
    let out = '';
    node.childNodes.forEach((child) => {
      if (child.nodeType === Node.TEXT_NODE) {
        out += child.textContent;
      } else if (child.nodeName === 'STRONG' || child.nodeName === 'B') {
        out += `**${child.textContent}**`;
      } else if (child.nodeName === 'EM' || child.nodeName === 'I') {
        out += `*${child.textContent}*`;
      } else if (child.nodeName === 'CODE') {
        out += `\`${child.textContent}\``;
      } else if (child.nodeName === 'BR') {
        out += '\n';
      } else {
        out += child.textContent;
      }
    });
    return escapeMd(out);
  };

  Array.from(root.children).forEach((element) => {
    const tag = element.nodeName;
    if (/^H[1-6]$/.test(tag)) {
      blocks.push(`${'#'.repeat(Number(tag[1]))} ${inlineText(element)}`);
      return;
    }
    if (tag === 'P' || tag === 'DIV') {
      const text = inlineText(element);
      if (text) blocks.push(text);
      return;
    }
    if (tag === 'UL' || tag === 'OL') {
      const lines = [];
      element.querySelectorAll(':scope > li').forEach((item) => {
        const checkbox = item.querySelector('input[type="checkbox"]');
        const label = item.querySelector('.task__text');
        const content = escapeMd((label ? label.textContent : item.textContent).replace(/^\s*\[[ xX]\]\s*/, ''));
        if (checkbox) {
          lines.push(`- [${checkbox.checked ? 'x' : ' '}] ${content}`);
        } else {
          lines.push(`- ${content}`);
        }
      });
      if (lines.length) blocks.push(lines.join('\n'));
      return;
    }
    if (tag === 'PRE') {
      const code = element.querySelector('code');
      const language = (code && code.className.match(/language-([a-z0-9]+)/i)) || [];
      const body = (code || element).textContent.replace(/\n$/, '');
      blocks.push(`\`\`\`${language[1] || ''}\n${body}\n\`\`\``);
      return;
    }
    if (tag === 'BLOCKQUOTE') {
      blocks.push(`> ${inlineText(element)}`);
      return;
    }
    if (tag === 'HR') {
      blocks.push('---');
      return;
    }
    const fallback = inlineText(element);
    if (fallback) blocks.push(fallback);
  });

  return `${blocks.join('\n\n')}\n`;
}

export function initNotes(config) {
  const cfg = config || {};
  const editor = document.querySelector('[data-note-editor]');
  if (!editor) return;
  const titleNode = editor.querySelector('[data-note-title]');
  const bodyNode = editor.querySelector('[data-note-body]');
  const noteId = editor.dataset.noteId || '';
  let timer = 0;
  let saving = false;

  async function save(immediate = false) {
    if (!noteId) return;
    window.clearTimeout(timer);
    const payload = {};
    if (titleNode) payload.title = titleNode.textContent.trim() || '无标题笔记';
    if (bodyNode) payload.content_md = htmlToMarkdown(bodyNode);

    setStatus('保存中…');
    try {
      const response = await fetch(`/api/notes/${noteId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (response.status === 401) {
        window.location.href = '/login';
        return;
      }
      const data = await response.json();
      if (!response.ok) throw new Error(data.message || '保存失败');
      const meta = editor.querySelector('[data-note-meta]');
      if (meta && data.data && data.data.meta_line) meta.textContent = data.data.meta_line;
      setStatus('已保存 · 刚刚');
      const cardTitle = document.querySelector('.note-card--active .note-card__title');
      if (cardTitle && payload.title) cardTitle.textContent = payload.title;
    } catch (error) {
      setStatus(`保存失败 · ${error.message}`, 'error');
    } finally {
      saving = false;
      if (immediate) setStatus('已保存 · 刚刚');
    }
  }

  function scheduleSave() {
    if (!noteId) return;
    setStatus('未保存…');
    window.clearTimeout(timer);
    timer = window.setTimeout(() => save(), SAVE_DEBOUNCE_MS);
  }

  [titleNode, bodyNode].forEach((node) => {
    if (!node) return;
    node.addEventListener('input', scheduleSave);
    node.addEventListener('blur', () => {
      if (timer) save();
    });
  });

  // 待办勾选：立即写库
  if (bodyNode) {
    bodyNode.addEventListener('change', (event) => {
      const target = event.target;
      if (!(target instanceof HTMLInputElement) || target.type !== 'checkbox') return;
      const item = target.closest('li');
      if (item) item.classList.toggle('task--done', target.checked);
      scheduleSave();
      save();
    });
  }

  // Ctrl / Cmd + S
  document.addEventListener('keydown', (event) => {
    const isS = event.key === 's' || event.key === 'S';
    if (!isS || !(event.metaKey || event.ctrlKey)) return;
    event.preventDefault();
    save(true);
  });

  // 新建
  document.querySelectorAll('[data-note-create]').forEach((button) => {
    button.addEventListener('click', async () => {
      try {
        const response = await fetch('/api/notes', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title: '无标题笔记' }),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.message || '创建失败');
        window.location.href = `/notes?note=${data.data.id}`;
      } catch (error) {
        window.ZS && window.ZS.showToast ? window.ZS.showToast(error.message) : window.alert(error.message);
      }
    });
  });

  // 删除
  const deleteButton = document.querySelector('[data-note-delete]');
  if (deleteButton) {
    deleteButton.addEventListener('click', async () => {
      if (!window.confirm('删除后可在回收站找回，确认删除这篇笔记？')) return;
      try {
        const response = await fetch(`/api/notes/${deleteButton.dataset.noteId}`, { method: 'DELETE' });
        if (!response.ok) throw new Error('删除失败');
        window.location.href = cfg.tag ? `/notes?tag=${encodeURIComponent(cfg.tag)}` : '/notes';
      } catch (error) {
        window.ZS && window.ZS.showToast ? window.ZS.showToast(error.message) : window.alert(error.message);
      }
    });
  }

  // 搜索防抖
  const searchInput = document.querySelector('[data-note-search]');
  if (searchInput) {
    let searchTimer = 0;
    searchInput.addEventListener('input', () => {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(() => {
        const url = new URL(window.location.href);
        const value = searchInput.value.trim();
        if (value) {
          url.searchParams.set('q', value);
        } else {
          url.searchParams.delete('q');
        }
        url.searchParams.delete('note');
        window.location.href = url.toString();
      }, SEARCH_DEBOUNCE_MS);
    });
  }

  // 新建后聚焦标题
  if (cfg.noteId && titleNode && titleNode.textContent.trim() === '无标题笔记') {
    titleNode.focus();
    const range = document.createRange();
    range.selectNodeContents(titleNode);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  setStatus('已同步');
}

export default initNotes;
