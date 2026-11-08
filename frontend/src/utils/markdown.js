/**
 * 渲染后的 DOM → Markdown。
 *
 * **从 `app/static/js/notes.js` 的 `htmlToMarkdown()` 逐行搬来**（B7 删除旧岛屿后此处即为唯一实现），
 * 覆盖 H1–H6 / 段落 / 待办列表 / 普通列表 / 代码块 / 引用 / 分割线。
 *
 * 为什么需要它：编辑区是 `contenteditable`，里面是**渲染后的 HTML**；
 * 只有把 HTML 还原成 Markdown 再 PUT，才能同时满足「写得进」和「右侧能渲染 H1 + 待办 + 代码块」。
 * 不引入 markdown 解析库（零依赖约束，见 README「前端零 CDN」）。
 */

/** 去掉不换行空格并 trim。 */
function escapeMd(text) {
  return (text || '').replace(/\u00a0/g, ' ').trim()
}

/**
 * 取行内文本（保留 **加粗** / *斜体* / `代码` 的轻量标记）。
 * @param {Node} node 元素节点
 * @returns {string} 行内 Markdown
 */
function inlineText(node) {
  let out = ''
  node.childNodes.forEach((child) => {
    if (child.nodeType === Node.TEXT_NODE) {
      out += child.textContent
    } else if (child.nodeName === 'STRONG' || child.nodeName === 'B') {
      out += `**${child.textContent}**`
    } else if (child.nodeName === 'EM' || child.nodeName === 'I') {
      out += `*${child.textContent}*`
    } else if (child.nodeName === 'CODE') {
      out += `\`${child.textContent}\``
    } else if (child.nodeName === 'BR') {
      out += '\n'
    } else {
      out += child.textContent
    }
  })
  return escapeMd(out)
}

/**
 * 把渲染后的 DOM 还原成 Markdown。
 * @param {HTMLElement|null} root 编辑区根节点
 * @returns {string} Markdown 文本（以换行结尾）
 */
export function htmlToMarkdown(root) {
  if (!root) return ''
  const blocks = []

  Array.from(root.children).forEach((element) => {
    const tag = element.nodeName

    if (/^H[1-6]$/.test(tag)) {
      blocks.push(`${'#'.repeat(Number(tag[1]))} ${inlineText(element)}`)
      return
    }

    if (tag === 'P' || tag === 'DIV') {
      const text = inlineText(element)
      if (text) blocks.push(text)
      return
    }

    if (tag === 'UL' || tag === 'OL') {
      const lines = []
      element.querySelectorAll(':scope > li').forEach((item) => {
        const checkbox = item.querySelector('input[type="checkbox"]')
        const label = item.querySelector('.task__text')
        const content = escapeMd(
          (label ? label.textContent : item.textContent).replace(/^\s*\[[ xX]\]\s*/, ''),
        )
        if (checkbox) {
          lines.push(`- [${checkbox.checked ? 'x' : ' '}] ${content}`)
        } else {
          lines.push(`- ${content}`)
        }
      })
      if (lines.length) blocks.push(lines.join('\n'))
      return
    }

    if (tag === 'PRE') {
      const code = element.querySelector('code')
      const language = (code && code.className.match(/language-([a-z0-9]+)/i)) || []
      const body = (code || element).textContent.replace(/\n$/, '')
      blocks.push(`\`\`\`${language[1] || ''}\n${body}\n\`\`\``)
      return
    }

    if (tag === 'BLOCKQUOTE') {
      blocks.push(`> ${inlineText(element)}`)
      return
    }

    if (tag === 'HR') {
      blocks.push('---')
      return
    }

    const fallback = inlineText(element)
    if (fallback) blocks.push(fallback)
  })

  return `${blocks.join('\n\n')}\n`
}

export default htmlToMarkdown
