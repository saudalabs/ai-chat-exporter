(() => {
  'use strict';

  if (window.__AI_CHAT_EXPORTER_LOADED__) return;
  window.__AI_CHAT_EXPORTER_LOADED__ = true;

  const KOFI_URL = 'https://ko-fi.com/saudalabs';

  const STORAGE_KEYS = {
    btnHidden: 'ai_ce_btn_hidden',
    kofiDismissed: 'ai_ce_kofi_dismissed',
    yamlFrontmatter: 'ai_ce_yaml_fm',
    bundle: 'ai_ce_bundle_v1',
  };

  function loadBundle() {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.bundle);
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr) ? arr : [];
    } catch (_) {
      return [];
    }
  }

  function saveBundle(arr) {
    try {
      localStorage.setItem(STORAGE_KEYS.bundle, JSON.stringify(arr.slice(0, 60)));
    } catch (_) {}
  }

  function readPref(key, fallback = false) {
    try {
      const v = localStorage.getItem(key);
      if (v === null) return fallback;
      return v === '1';
    } catch (_) {
      return fallback;
    }
  }

  function writePref(key, value) {
    try {
      localStorage.setItem(key, value ? '1' : '0');
    } catch (_) {}
  }

  function normalizeSearch(str) {
    return (str || '')
      .toLowerCase()
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '');
  }

  function safeFilename(str) {
    const cleaned = String(str || 'ai-conversation')
      .replace(/[<>:"/\\|?*\x00-\x1f]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 80);
    return cleaned || 'ai-conversation';
  }

  function escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  async function copyToClipboard(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_) {}
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.top = '-9999px';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch (_) {
      return false;
    }
  }

  function downloadBlob(filename, contentStr, mimeType) {
    const blob = new Blob([contentStr], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  // ---------- Platform Detection ----------
  function detectPlatform() {
    const host = location.hostname.toLowerCase();
    if (host.includes('chatgpt.com') || host.includes('chat.openai.com')) {
      return { id: 'chatgpt', name: 'ChatGPT', color: '#10a37f' };
    }
    if (host.includes('claude.ai')) {
      return { id: 'claude', name: 'Claude', color: '#c96442' };
    }
    if (host.includes('gemini.google.com')) {
      return { id: 'gemini', name: 'Gemini', color: '#1a73e8' };
    }
    if (host.includes('grok.com') || (host.includes('x.com') && location.pathname.startsWith('/i/grok'))) {
      return { id: 'grok', name: 'Grok', color: '#111827' };
    }
    if (host.includes('perplexity.ai')) {
      return { id: 'perplexity', name: 'Perplexity', color: '#0d9488' };
    }
    return { id: 'unknown', name: 'AI Chat', color: '#4f46e5' };
  }

  // ---------- Clean DOM-to-Markdown Converter ----------
  function extractCodeLanguage(preEl) {
    const code = preEl.querySelector('code');
    if (code) {
      const m = (code.className || '').match(/language-([a-zA-Z0-9_+#.-]+)/);
      if (m) return m[1];
    }
    const header = preEl.querySelector('[class*="lang"], span');
    if (header && header.textContent) {
      const candidate = header.textContent.trim().toLowerCase();
      if (/^[a-z0-9_+#.-]{1,18}$/.test(candidate) && candidate !== 'copy' && candidate !== 'copy code') {
        return candidate;
      }
    }
    return '';
  }

  function domToMarkdown(root) {
    if (!root) return '';

    function walk(node, listDepth = 0) {
      if (!node) return '';
      if (node.nodeType === Node.TEXT_NODE) {
        return node.nodeValue || '';
      }
      if (node.nodeType !== Node.ELEMENT_NODE) return '';

      const tag = node.tagName.toLowerCase();
      // Skip UI chrome buttons, icons, screen-reader duplicates
      if (
        tag === 'button' ||
        tag === 'svg' ||
        tag === 'style' ||
        tag === 'script' ||
        tag === 'noscript' ||
        node.getAttribute('aria-hidden') === 'true' ||
        node.classList.contains('sr-only') ||
        node.classList.contains('cdk-visually-hidden')
      ) {
        return '';
      }

      if (tag === 'pre') {
        const lang = extractCodeLanguage(node);
        const codeEl = node.querySelector('code') || node;
        const codeText = (codeEl.textContent || '').replace(/\n$/, '');
        return `\n\n\`\`\`${lang}\n${codeText}\n\`\`\`\n\n`;
      }

      if (tag === 'code') {
        const txt = (node.textContent || '').trim();
        return txt ? `\`${txt.replace(/`/g, '\\`')}\`` : '';
      }

      if (tag === 'br') return '\n';
      if (tag === 'hr') return '\n\n---\n\n';

      const childrenText = () =>
        Array.from(node.childNodes)
          .map((c) => walk(c, listDepth))
          .join('');

      if (/^h[1-6]$/.test(tag)) {
        const level = Number(tag[1]);
        const txt = childrenText().trim();
        return txt ? `\n\n${'#'.repeat(level)} ${txt}\n\n` : '';
      }

      if (tag === 'strong' || tag === 'b') {
        const txt = childrenText().trim();
        return txt ? `**${txt}**` : '';
      }
      if (tag === 'em' || tag === 'i') {
        const txt = childrenText().trim();
        return txt ? `*${txt}*` : '';
      }
      if (tag === 'del' || tag === 's') {
        const txt = childrenText().trim();
        return txt ? `~~${txt}~~` : '';
      }

      if (tag === 'a') {
        const href = node.getAttribute('href') || '';
        const txt = childrenText().trim() || href;
        if (href && /^https?:\/\//i.test(href)) {
          return `[${txt}](${href})`;
        }
        return txt;
      }

      if (tag === 'blockquote') {
        const txt = childrenText().trim();
        if (!txt) return '';
        const quoted = txt
          .split('\n')
          .map((l) => `> ${l}`)
          .join('\n');
        return `\n\n${quoted}\n\n`;
      }

      if (tag === 'ul' || tag === 'ol') {
        const items = Array.from(node.children).filter((c) => c.tagName && c.tagName.toLowerCase() === 'li');
        const indent = '  '.repeat(listDepth);
        const lines = items.map((li, i) => {
          const prefix = tag === 'ol' ? `${i + 1}. ` : '- ';
          const body = Array.from(li.childNodes)
            .map((c) => walk(c, listDepth + 1))
            .join('')
            .trim()
            .replace(/\n+/g, '\n' + indent + '  ');
          return `${indent}${prefix}${body}`;
        });
        return `\n\n${lines.join('\n')}\n\n`;
      }

      if (tag === 'table') {
        const rows = Array.from(node.querySelectorAll('tr')).map((tr) =>
          Array.from(tr.children).map((cell) =>
            (cell.textContent || '').trim().replace(/\|/g, '\\|').replace(/\s+/g, ' ')
          )
        );
        if (!rows.length) return '';
        const colCount = Math.max(...rows.map((r) => r.length));
        const padRow = (r) => {
          const out = r.slice();
          while (out.length < colCount) out.push('');
          return `| ${out.join(' | ')} |`;
        };
        const mdRows = [padRow(rows[0]), `| ${Array(colCount).fill('---').join(' | ')} |`];
        for (let i = 1; i < rows.length; i++) mdRows.push(padRow(rows[i]));
        return `\n\n${mdRows.join('\n')}\n\n`;
      }

      if (tag === 'p' || tag === 'div' || tag === 'section' || tag === 'article') {
        const txt = childrenText();
        if (tag === 'p') return `\n\n${txt.trim()}\n\n`;
        return txt;
      }

      return childrenText();
    }

    return walk(root)
      .replace(/\r\n/g, '\n')
      .replace(/[ \t]+\n/g, '\n')
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }

  function sortByDocumentOrder(nodes) {
    return nodes.slice().sort((a, b) => {
      if (a === b) return 0;
      const pos = a.compareDocumentPosition(b);
      return pos & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
    });
  }

  // ---------- Platform-Specific Conversation Extractors ----------
  function extractChatGpt() {
    const title = (document.title || 'ChatGPT Conversation').replace(/\s*[-|]\s*ChatGPT\s*$/i, '').trim();
    const nodes = Array.from(document.querySelectorAll('[data-message-author-role]'));
    const messages = [];

    for (const node of nodes) {
      const roleRaw = (node.getAttribute('data-message-author-role') || '').toLowerCase();
      if (roleRaw !== 'user' && roleRaw !== 'assistant') continue;
      const contentRoot =
        node.querySelector('.markdown, [class*="markdown"], .whitespace-pre-wrap') || node;
      const markdown = domToMarkdown(contentRoot);
      const plain = (contentRoot.textContent || '').trim();
      if (!markdown && !plain) continue;
      messages.push({
        role: roleRaw,
        markdown: markdown || plain,
        plain: plain || markdown,
      });
    }

    return { title: title || 'ChatGPT Conversation', messages };
  }

  function extractClaude() {
    const title = (document.title || 'Claude Conversation').replace(/\s*[-|]\s*Claude\s*$/i, '').trim();
    const userNodes = Array.from(document.querySelectorAll('[data-testid="user-message"]'));
    const assistantSelectors = [
      '.font-claude-response',
      '.font-claude-message',
      '[data-testid="assistant-message"]',
      'div[class*="font-claude-response"]',
    ];
    let assistantNodes = [];
    for (const sel of assistantSelectors) {
      const found = Array.from(document.querySelectorAll(sel));
      if (found.length > 0) {
        assistantNodes = found;
        break;
      }
    }

    // Remove nested duplicates
    const filterTopLevel = (arr) => arr.filter((n) => !arr.some((other) => other !== n && other.contains(n)));
    const users = filterTopLevel(userNodes).map((node) => ({ role: 'user', node }));
    const assistants = filterTopLevel(assistantNodes).map((node) => ({ role: 'assistant', node }));

    const combined = [...users, ...assistants].sort((a, b) => {
      const pos = a.node.compareDocumentPosition(b.node);
      return pos & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
    });

    const messages = [];
    for (const item of combined) {
      const markdown = domToMarkdown(item.node);
      const plain = (item.node.textContent || '').trim();
      if (!markdown && !plain) continue;
      messages.push({
        role: item.role,
        markdown: markdown || plain,
        plain: plain || markdown,
      });
    }

    return { title: title || 'Claude Conversation', messages };
  }

  function extractGemini() {
    const titleEl = document.querySelector('.conversation-title, [data-test-id="conversation-title"]');
    const title = (
      (titleEl && titleEl.textContent) ||
      (document.title || 'Gemini Conversation').replace(/\s*[-|]\s*(Google\s+)?Gemini\s*$/i, '')
    ).trim();

    const userEls = Array.from(
      document.querySelectorAll('user-query, .user-query-container, [data-test-id="user-query"]')
    );
    const modelEls = Array.from(
      document.querySelectorAll('model-response, .model-response-text, [data-test-id="model-response"]')
    );

    const filterTopLevel = (arr) => arr.filter((n) => !arr.some((other) => other !== n && other.contains(n)));
    const all = [
      ...filterTopLevel(userEls).map((node) => ({ role: 'user', node })),
      ...filterTopLevel(modelEls).map((node) => ({ role: 'assistant', node })),
    ];

    const orderedNodes = sortByDocumentOrder(all.map((x) => x.node));
    const roleMap = new Map(all.map((x) => [x.node, x.role]));

    const messages = [];
    for (const node of orderedNodes) {
      const role = roleMap.get(node);
      const target =
        role === 'user'
          ? (node.querySelector('.query-text, .user-query-bubble-with-background, p') || node)
          : (node.querySelector('message-content, .markdown, .model-response-text') || node);
      const markdown = domToMarkdown(target);
      const plain = (target.textContent || '').trim();
      if (!markdown && !plain) continue;
      messages.push({
        role,
        markdown: markdown || plain,
        plain: plain || markdown,
      });
    }

    return { title: title || 'Gemini Conversation', messages };
  }

  function extractGrok() {
    const title = (document.title || 'Grok Conversation').replace(/\s*[-|/]\s*(Grok|X)\s*$/i, '').trim();
    const filterTop = (arr) => arr.filter((n) => !arr.some((o) => o !== n && o.contains(n)));
    const bubbles = filterTop(Array.from(document.querySelectorAll('.message-bubble, [data-testid="message"], [class*="response-content-markdown"]')));
    const messages = [];

    if (bubbles.length > 0) {
      bubbles.forEach((node, idx) => {
        const cls = (node.className || '') + ' ' + ((node.parentElement && node.parentElement.className) || '');
        const isUser = /items-end|justify-end|user|bg-surface-l2/i.test(cls) || (!node.querySelector('.response-content-markdown, pre, table') && idx % 2 === 0);
        const markdown = domToMarkdown(node);
        const plain = (node.textContent || '').trim();
        if (!markdown && !plain) return;
        messages.push({ role: isUser ? 'user' : 'assistant', markdown: markdown || plain, plain: plain || markdown });
      });
    } else {
      // Fallback for X embedded Grok or updated markup
      const blocks = filterTop(Array.from(document.querySelectorAll('main [dir="auto"], main .prose, main [class*="markdown"]')));
      blocks.forEach((node, idx) => {
        const markdown = domToMarkdown(node);
        const plain = (node.textContent || '').trim();
        if (plain.length < 2) return;
        messages.push({ role: idx % 2 === 0 ? 'user' : 'assistant', markdown: markdown || plain, plain });
      });
    }
    return { title: title || 'Grok Conversation', messages };
  }

  function extractPerplexity() {
    const title = (document.title || 'Perplexity Thread').replace(/\s*[-|]\s*Perplexity\s*$/i, '').trim();
    const filterTop = (arr) => arr.filter((n) => !arr.some((o) => o !== n && o.contains(n)));
    const qNodes = filterTop(Array.from(document.querySelectorAll('h1, [class*="query"], [data-testid="query-text"]')));
    const aNodes = filterTop(Array.from(document.querySelectorAll('.prose, [class*="markdown-content"], [dir="auto"].prose')));

    const all = [
      ...qNodes.map((node) => ({ role: 'user', node })),
      ...aNodes.map((node) => ({ role: 'assistant', node })),
    ];
    const ordered = sortByDocumentOrder(all.map((x) => x.node));
    const roleMap = new Map(all.map((x) => [x.node, x.role]));
    const messages = [];
    for (const node of ordered) {
      const markdown = domToMarkdown(node);
      const plain = (node.textContent || '').trim();
      if (!markdown && !plain) continue;
      messages.push({ role: roleMap.get(node), markdown: markdown || plain, plain: plain || markdown });
    }
    return { title: title || 'Perplexity Thread', messages };
  }

  function extractConversation() {
    const platform = detectPlatform();
    let res;
    if (platform.id === 'chatgpt') res = extractChatGpt();
    else if (platform.id === 'claude') res = extractClaude();
    else if (platform.id === 'gemini') res = extractGemini();
    else if (platform.id === 'grok') res = extractGrok();
    else if (platform.id === 'perplexity') res = extractPerplexity();
    else res = { title: document.title || 'Conversation', messages: [] };

    const messages = (res.messages || []).map((m, idx) => ({
      index: idx + 1,
      role: m.role,
      markdown: m.markdown,
      plain: m.plain,
      searchText: normalizeSearch(m.plain),
    }));

    return {
      platform,
      title: res.title || `${platform.name} Conversation`,
      url: location.href,
      exportedAt: new Date().toISOString(),
      messages,
    };
  }

  // ---------- Formatters (MD / TXT / JSON / Printable HTML) ----------
  function formatMarkdownExport(conv, msgs, withFrontmatter) {
    const lines = [];
    if (withFrontmatter) {
      lines.push('---');
      lines.push(`title: "${conv.title.replace(/"/g, '\\"')}"`);
      lines.push(`platform: ${conv.platform.name}`);
      lines.push(`url: ${conv.url}`);
      lines.push(`exported_at: ${conv.exportedAt}`);
      lines.push(`messages: ${msgs.length}`);
      lines.push('---');
      lines.push('');
    }
    lines.push(`# ${conv.title}`);
    lines.push('');
    lines.push(`- **Platform:** ${conv.platform.name}`);
    lines.push(`- **Source:** ${conv.url}`);
    lines.push(`- **Exported:** ${conv.exportedAt.slice(0, 10)}`);
    lines.push('');
    lines.push('---');
    lines.push('');

    for (const m of msgs) {
      const heading = m.role === 'user' ? '## User' : `## ${conv.platform.name}`;
      lines.push(heading);
      lines.push('');
      lines.push(m.markdown);
      lines.push('');
      lines.push('---');
      lines.push('');
    }
    return lines.join('\n');
  }

  function formatPlainExport(conv, msgs) {
    const blocks = [
      `${conv.title} (${conv.platform.name})`,
      `URL: ${conv.url}`,
      `Exported: ${conv.exportedAt.slice(0, 10)}`,
      '========================================',
      '',
    ];
    for (const m of msgs) {
      const label = m.role === 'user' ? 'USER' : conv.platform.name.toUpperCase();
      blocks.push(`[${label}]`);
      blocks.push(m.plain);
      blocks.push('');
      blocks.push('----------------------------------------');
      blocks.push('');
    }
    return blocks.join('\n');
  }

  function formatJsonExport(conv, msgs) {
    return JSON.stringify(
      {
        title: conv.title,
        platform: conv.platform.name,
        url: conv.url,
        exportedAt: conv.exportedAt,
        messageCount: msgs.length,
        messages: msgs.map(({ index, role, markdown, plain }) => ({
          index,
          role,
          markdown,
          plain,
        })),
      },
      null,
      2
    );
  }

  function formatHtmlExport(conv, msgs) {
    const itemsHtml = msgs
      .map((m) => {
        const isUser = m.role === 'user';
        const roleLabel = isUser ? 'User' : conv.platform.name;
        const body = escapeHtml(m.markdown).replace(/\n/g, '<br>');
        return `<section class="msg ${isUser ? 'user' : 'assistant'}">
          <div class="role">${escapeHtml(roleLabel)}</div>
          <div class="content">${body}</div>
        </section>`;
      })
      .join('\n');

    return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>${escapeHtml(conv.title)}</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; max-width: 820px; margin: 32px auto; padding: 0 20px; color: #181c24; line-height: 1.6; background: #fff; }
  header { border-bottom: 2px solid #e5e7eb; padding-bottom: 14px; margin-bottom: 24px; }
  h1 { margin: 0 0 6px; font-size: 22px; }
  .meta { font-size: 13px; color: #5b6474; }
  .msg { border: 1px solid #e5e7eb; border-radius: 12px; padding: 14px 16px; margin-bottom: 14px; }
  .msg.user { background: #f8fafc; border-left: 4px solid #2563eb; }
  .msg.assistant { background: #ffffff; border-left: 4px solid ${conv.platform.color}; }
  .role { font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: #475569; margin-bottom: 6px; }
  .content { font-size: 14px; word-break: break-word; }
  @media print { body { margin: 0; } .msg { break-inside: avoid; } }
</style>
</head>
<body>
  <header>
    <h1>${escapeHtml(conv.title)}</h1>
    <div class="meta">${escapeHtml(conv.platform.name)} · Exported ${escapeHtml(conv.exportedAt.slice(0, 10))} · ${escapeHtml(conv.url)}</div>
  </header>
  ${itemsHtml}
</body>
</html>`;
  }

  // ---------- Scoped Styles ----------
  const STYLES = `
    /* High-contrast native header Export button (top-right, next to Share) */
    .ai-ce-header-btn {
      appearance: none;
      border: 1px solid rgba(99, 102, 241, 0.75);
      background: linear-gradient(135deg, #4338ca 0%, #6366f1 100%);
      color: #ffffff !important;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 12.5px;
      font-weight: 700;
      padding: 6px 12px;
      border-radius: 999px;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      margin: 0 8px;
      white-space: nowrap;
      line-height: 1.25;
      box-shadow: 0 2px 10px rgba(79, 70, 229, 0.35);
      transition: transform 0.12s ease, filter 0.14s ease;
    }
    .ai-ce-header-btn:hover {
      filter: brightness(1.08);
      transform: translateY(-1px);
    }
    .ai-ce-header-dot {
      width: 7px;
      height: 7px;
      border-radius: 999px;
      background: #a5f3fc;
      flex-shrink: 0;
    }
    .ai-ce-bundle-bar {
      background: #eef2ff;
      border-bottom: 1px solid #d7defa;
      padding: 7px 18px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      flex-wrap: wrap;
      font-size: 12px;
      color: #312e81;
    }

    /* Native item injected inside "..." menus */
    .ai-ce-menu-item {
      appearance: none;
      border: none;
      border-top: 1px solid rgba(128, 128, 128, 0.22);
      background: transparent;
      color: inherit;
      width: 100%;
      text-align: left;
      padding: 8px 12px;
      margin-top: 4px;
      font-family: inherit;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      border-radius: 6px;
    }
    .ai-ce-menu-item:hover {
      background: rgba(99, 102, 241, 0.16);
    }
    .ai-ce-menu-tag {
      font-size: 10.5px;
      opacity: 0.75;
      font-weight: 500;
    }

    /* Export format hover help bar (SaudaLabs standard) */
    .ai-ce-help-bar {
      background: #f8f9fc;
      border-bottom: 1px solid #e6e8ee;
      padding: 7px 18px;
      font-size: 11.5px;
      line-height: 1.4;
      color: #4a5364;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .ai-ce-help-title {
      font-weight: 700;
      color: #1f2532;
      font-size: 11.5px;
    }

    #ai-ce-launcher {
      position: fixed;
      bottom: 20px;
      right: 20px;
      z-index: 99990;
      display: none;
      align-items: center;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      color-scheme: light;
    }
    #ai-ce-launcher.ai-ce-visible { display: flex; }
    #ai-ce-launcher.ai-ce-collapsed { right: 0; }
    .ai-ce-pill {
      display: inline-flex;
      align-items: center;
      background: linear-gradient(135deg, #1e293b 0%, #4f46e5 100%);
      border-radius: 999px;
      box-shadow: 0 4px 16px rgba(79, 70, 229, 0.35), 0 1px 3px rgba(0, 0, 0, 0.25);
      overflow: hidden;
      transition: transform 0.15s ease, box-shadow 0.15s ease;
    }
    .ai-ce-pill:hover {
      transform: translateY(-1px);
      box-shadow: 0 6px 20px rgba(79, 70, 229, 0.45), 0 2px 5px rgba(0, 0, 0, 0.28);
    }
    .ai-ce-open-btn {
      appearance: none;
      border: none;
      background: transparent;
      color: #ffffff;
      font-size: 13px;
      font-weight: 600;
      padding: 9px 12px 9px 14px;
      cursor: pointer;
      white-space: nowrap;
      font-family: inherit;
    }
    .ai-ce-hide-btn {
      appearance: none;
      border: none;
      border-left: 1px solid rgba(255, 255, 255, 0.25);
      background: transparent;
      color: rgba(255, 255, 255, 0.92);
      font-size: 14px;
      line-height: 1;
      padding: 9px 11px;
      cursor: pointer;
      font-family: inherit;
    }
    .ai-ce-hide-btn:hover { background: rgba(0, 0, 0, 0.18); color: #fff; }
    .ai-ce-tab-btn {
      appearance: none;
      border: none;
      background: linear-gradient(135deg, #1e293b 0%, #4f46e5 100%);
      color: #ffffff;
      font-size: 12px;
      font-weight: 700;
      padding: 9px 11px 9px 13px;
      border-radius: 999px 0 0 999px;
      cursor: pointer;
      box-shadow: 0 3px 12px rgba(79, 70, 229, 0.35);
      font-family: inherit;
    }
    .ai-ce-tab-btn:hover { padding-right: 15px; }

    #ai-ce-backdrop {
      position: fixed;
      inset: 0;
      z-index: 99999;
      background: rgba(12, 15, 24, 0.62);
      backdrop-filter: blur(3px);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 18px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      color-scheme: light;
    }
    #ai-ce-backdrop.ai-ce-open { display: flex; }

    #ai-ce-modal {
      width: min(880px, 96vw);
      max-height: 90vh;
      background: #f8f9fc;
      color: #181c24;
      border-radius: 16px;
      box-shadow: 0 24px 64px rgba(0, 0, 0, 0.38);
      display: flex;
      flex-direction: column;
      overflow: hidden;
      border: 1px solid rgba(0, 0, 0, 0.08);
    }
    .ai-ce-header {
      background: #ffffff;
      padding: 14px 18px;
      border-bottom: 1px solid #e6e8ee;
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
    }
    .ai-ce-title {
      font-size: 15.5px;
      font-weight: 700;
      margin: 0;
      color: #12151c;
    }
    .ai-ce-sub {
      font-size: 12px;
      color: #5b6476;
      margin-top: 3px;
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .ai-ce-badge {
      display: inline-flex;
      align-items: center;
      font-size: 11px;
      font-weight: 700;
      color: #ffffff;
      padding: 2px 8px;
      border-radius: 999px;
    }
    .ai-ce-close {
      appearance: none;
      border: 1px solid #e2e5ec;
      background: #ffffff;
      color: #495163;
      width: 30px;
      height: 30px;
      border-radius: 8px;
      font-size: 16px;
      cursor: pointer;
    }
    .ai-ce-close:hover { background: #f2f4f8; color: #111; }

    .ai-ce-toolbar {
      background: #ffffff;
      padding: 10px 18px;
      border-bottom: 1px solid #e6e8ee;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }
    .ai-ce-search {
      flex: 1 1 200px;
      min-width: 150px;
      padding: 7px 11px;
      border: 1px solid #d5dae4;
      border-radius: 8px;
      font-size: 13px;
      background: #f9fafc;
      color: #181c24;
      outline: none;
      font-family: inherit;
    }
    .ai-ce-search:focus {
      border-color: #4f46e5;
      background: #ffffff;
      box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.14);
    }
    .ai-ce-check {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 12.5px;
      color: #363e4d;
      cursor: pointer;
      user-select: none;
      padding: 4px 6px;
      border-radius: 6px;
    }
    .ai-ce-check:hover { background: #f2f4f8; }

    .ai-ce-actions {
      background: #f1f4f9;
      padding: 8px 18px;
      border-bottom: 1px solid #e6e8ee;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      flex-wrap: wrap;
    }
    .ai-ce-stats { font-size: 12px; color: #525d72; font-weight: 500; }
    .ai-ce-btn-group { display: flex; gap: 6px; flex-wrap: wrap; }
    .ai-ce-btn {
      appearance: none;
      border: 1px solid #cfd6e1;
      background: #ffffff;
      color: #181c24;
      font-size: 12px;
      font-weight: 600;
      padding: 6px 10px;
      border-radius: 8px;
      cursor: pointer;
      font-family: inherit;
    }
    .ai-ce-btn:hover:not(:disabled) { background: #e8edf5; }
    .ai-ce-btn:disabled { opacity: 0.45; cursor: not-allowed; }
    .ai-ce-btn-primary {
      background: #4f46e5;
      border-color: #4f46e5;
      color: #ffffff;
    }
    .ai-ce-btn-primary:hover:not(:disabled) { background: #4338ca; }

    .ai-ce-body {
      flex: 1;
      overflow-y: auto;
      padding: 12px 18px;
      min-height: 220px;
    }
    .ai-ce-empty {
      text-align: center;
      padding: 36px 20px;
      color: #556074;
      font-size: 13.5px;
      line-height: 1.5;
    }
    .ai-ce-list { display: flex; flex-direction: column; gap: 8px; }
    .ai-ce-msg {
      background: #ffffff;
      border: 1px solid #e4e8f0;
      border-radius: 10px;
      padding: 10px 13px;
    }
    .ai-ce-msg.user { border-left: 4px solid #2563eb; background: #fbfdff; }
    .ai-ce-msg.assistant { border-left: 4px solid #4f46e5; }
    .ai-ce-msg-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 5px;
    }
    .ai-ce-role {
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: #475569;
    }
    .ai-ce-msg-copy {
      appearance: none;
      border: 1px solid #dce2ec;
      background: #f8fafc;
      color: #334155;
      font-size: 11px;
      font-weight: 600;
      padding: 2px 7px;
      border-radius: 6px;
      cursor: pointer;
      font-family: inherit;
    }
    .ai-ce-msg-copy:hover { background: #e2e8f0; }
    .ai-ce-msg-text {
      font-size: 13px;
      line-height: 1.5;
      color: #1c222e;
      white-space: pre-wrap;
      word-break: break-word;
      max-height: 220px;
      overflow-y: auto;
    }

    .ai-ce-footer {
      border-top: 1px solid #e6e8ee;
      background: #ffffff;
      padding: 10px 18px;
    }
    .ai-ce-kofi-card {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      background: #f6fbfe;
      border: 1px solid #d5edf9;
      border-radius: 10px;
      padding: 9px 12px;
      flex-wrap: wrap;
    }
    .ai-ce-kofi-text {
      display: flex;
      flex-direction: column;
      gap: 2px;
      font-size: 12px;
      color: #4a5568;
      flex: 1 1 260px;
    }
    .ai-ce-kofi-title { font-weight: 700; color: #1f2430; }
    .ai-ce-kofi-actions { display: flex; align-items: center; gap: 8px; }
    .ai-ce-kofi-link {
      text-decoration: none;
      background: #29abe0;
      color: #ffffff;
      font-weight: 600;
      font-size: 12px;
      padding: 6px 11px;
      border-radius: 8px;
      white-space: nowrap;
    }
    .ai-ce-kofi-link:hover { filter: brightness(0.94); }
    .ai-ce-kofi-dismiss {
      appearance: none;
      border: none;
      background: transparent;
      color: #7b8498;
      font-size: 14px;
      cursor: pointer;
      padding: 4px 6px;
      border-radius: 6px;
    }
    .ai-ce-kofi-dismiss:hover { background: rgba(0, 0, 0, 0.06); color: #222; }
    .ai-ce-footer-mini {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      font-size: 11.5px;
      color: #6b7486;
      flex-wrap: wrap;
    }
    .ai-ce-footer-mini a { color: #1d8ec2; text-decoration: none; font-weight: 600; }
    .ai-ce-footer-mini a:hover { text-decoration: underline; }
  `;

  function injectStyles() {
    if (document.getElementById('ai-ce-styles')) return;
    const style = document.createElement('style');
    style.id = 'ai-ce-styles';
    style.textContent = STYLES;
    (document.head || document.documentElement).appendChild(style);
  }

  // ---------- App State ----------
  let convData = null;
  let searchQuery = '';
  let includeUser = true;
  let includeAssistant = true;
  let withFrontmatter = readPref(STORAGE_KEYS.yamlFrontmatter, false);
  let btnHidden = readPref(STORAGE_KEYS.btnHidden, false);
  let kofiDismissed = readPref(STORAGE_KEYS.kofiDismissed, false);
  let hoveredExportKind = null;
  let bundleItems = loadBundle();

  let launcher = null;
  let backdrop = null;
  let titleEl = null;
  let subEl = null;
  let searchInput = null;
  let statsEl = null;
  let helpTitleEl = null;
  let helpBodyEl = null;
  let bundleLabelEl = null;
  let addBundleBtn = null;
  let dlBundleMdBtn = null;
  let dlBundleJsonBtn = null;
  let clearBundleBtn = null;
  let bodyArea = null;
  let footerArea = null;
  let copyMdBtn = null;
  let copyTxtBtn = null;
  let dlMdBtn = null;
  let dlTxtBtn = null;
  let dlJsonBtn = null;
  let dlHtmlBtn = null;

  function updateBundleUI() {
    bundleItems = loadBundle();
    const n = bundleItems.length;
    if (bundleLabelEl) {
      bundleLabelEl.textContent = n
        ? `Multi-Chat Bundle: ${n} conversation${n === 1 ? '' : 's'} queued on ${detectPlatform().name}`
        : 'Want to export multiple chats at once? Click "+ Add to Bundle" in each chat, then export all together.';
    }
    if (dlBundleMdBtn) dlBundleMdBtn.disabled = n === 0;
    if (dlBundleJsonBtn) dlBundleJsonBtn.disabled = n === 0;
    if (clearBundleBtn) clearBundleBtn.disabled = n === 0;
  }

  function exportBundleMarkdown() {
    const list = loadBundle();
    if (!list.length) return '';
    const out = [
      `# AI Conversations Bundle (${list.length} chats)`,
      '',
      `- **Exported:** ${new Date().toISOString().slice(0, 10)}`,
      '',
      '---',
      '',
    ];
    list.forEach((c, i) => {
      out.push(`# ${i + 1}. ${c.title}`);
      out.push('');
      out.push(`- **Platform:** ${c.platform} · **URL:** ${c.url} · **Messages:** ${c.messages.length}`);
      out.push('');
      for (const m of c.messages) {
        out.push(m.role === 'user' ? '### User' : `### ${c.platform}`);
        out.push('');
        out.push(m.markdown);
        out.push('');
      }
      out.push('---');
      out.push('');
    });
    return out.join('\n');
  }

  function getExportHelpInfo(kind) {
    const msgs = getFilteredMessages();
    const count = msgs.length;
    const msgWord = count === 1 ? 'message' : 'messages';
    const rolesNote =
      includeUser && includeAssistant
        ? 'both User and Assistant messages'
        : includeUser
          ? 'User messages only'
          : includeAssistant
            ? 'Assistant messages only'
            : '0 messages (enable User or Assistant)';

    if (kind === 'copy_md') {
      return {
        title: `Copy Markdown to Clipboard — ${count} ${msgWord}`,
        body: `Copies ${rolesNote} with headings, lists, links, and fenced code blocks straight to your clipboard${withFrontmatter ? ' (with YAML frontmatter at top)' : ''} — ready to paste into Obsidian, Notion, or GitHub.`,
      };
    }
    if (kind === 'copy_txt') {
      return {
        title: `Copy Plain Text to Clipboard — ${count} ${msgWord}`,
        body: `Copies clean text without Markdown symbols for ${rolesNote}, with [USER] / [${convData ? convData.platform.name.toUpperCase() : 'AI'}] labels separated by dashed lines — great for Docs or email.`,
      };
    }
    if (kind === 'md') {
      return {
        title: `Markdown file (.md) — ${count} ${msgWord}`,
        body: `Downloads a clean .md note containing title, source URL, date, and ${rolesNote} with preserved code blocks and formatting${withFrontmatter ? ' + YAML frontmatter for Obsidian' : ''}.`,
      };
    }
    if (kind === 'txt') {
      return {
        title: `Plain text file (.txt) — ${count} ${msgWord}`,
        body: `Downloads a universal .txt file with ${rolesNote} labeled clearly and separated by dashed lines. Opens in Notepad, Word, or any text editor.`,
      };
    }
    if (kind === 'json') {
      return {
        title: `Structured JSON (.json) — ${count} ${msgWord}`,
        body: `Best for backups, scripts, or importing into other tools. Includes metadata (title, platform, URL, export date) plus an array of every message with both Markdown and plain text.`,
      };
    }
    if (kind === 'html') {
      return {
        title: `Standalone Printable Webpage (.html) — ${count} ${msgWord}`,
        body: `Downloads a self-contained offline webpage with clean styled cards for ${rolesNote}. Double-click to read in any browser, or press Ctrl+P to save as a neat PDF.`,
      };
    }
    if (kind === 'bundle_add') {
      return {
        title: 'Add Current Chat to Local Multi-Chat Bundle',
        body: 'Saves this conversation into your local browser queue so you can open other chats, add them too, and download all of them in a single Markdown or JSON file.',
      };
    }
    if (kind === 'bundle_md') {
      return {
        title: `Export Bundle as Single Markdown (${bundleItems.length} chats)`,
        body: 'Combines every conversation you added to the bundle into one structured .md archive — ready for Obsidian, Notion, or backups.',
      };
    }
    if (kind === 'bundle_json') {
      return {
        title: `Export Bundle as JSON (${bundleItems.length} chats)`,
        body: 'Exports all queued conversations in a single structured .json archive for backups or scripts.',
      };
    }
    return {
      title: `Ready to export ${count} ${msgWord}`,
      body: 'Hover over any export button above to see what format it produces, what fields are included, and where it works best.',
    };
  }

  function updateExportHelpUI() {
    if (!helpTitleEl || !helpBodyEl) return;
    const info = getExportHelpInfo(hoveredExportKind);
    helpTitleEl.textContent = info.title;
    helpBodyEl.textContent = info.body;
  }

  function renderLauncher() {
    if (!launcher) return;
    launcher.replaceChildren();
    launcher.classList.toggle('ai-ce-collapsed', btnHidden);

    if (btnHidden) {
      const tab = el('button', 'ai-ce-tab-btn', 'AI');
      tab.type = 'button';
      tab.title = 'Open AI Chat Exporter';
      tab.onclick = () => {
        btnHidden = false;
        writePref(STORAGE_KEYS.btnHidden, false);
        renderLauncher();
        openModal();
      };
      launcher.appendChild(tab);
      return;
    }

    const pill = el('div', 'ai-ce-pill');
    const openBtn = el('button', 'ai-ce-open-btn', 'Export Chat');
    openBtn.type = 'button';
    openBtn.title = 'Export this AI conversation to Markdown, TXT, JSON or HTML';
    openBtn.onclick = () => openModal();

    const hideBtn = el('button', 'ai-ce-hide-btn', '×');
    hideBtn.type = 'button';
    hideBtn.title = 'Collapse button to side edge';
    hideBtn.onclick = (e) => {
      e.stopPropagation();
      btnHidden = true;
      writePref(STORAGE_KEYS.btnHidden, true);
      renderLauncher();
    };

    pill.append(openBtn, hideBtn);
    launcher.appendChild(pill);
  }

  function renderFooter() {
    if (!footerArea) return;
    footerArea.replaceChildren();

    if (!kofiDismissed) {
      const card = el('div', 'ai-ce-kofi-card');
      const textBox = el('div', 'ai-ce-kofi-text');
      textBox.appendChild(el('span', 'ai-ce-kofi-title', '☕ 100% free, open & private — built by an indie maker (SaudaLabs)'));
      textBox.appendChild(
        el('span', '', 'Saved you time, or want a feature / custom tweak? Say hi or support development on Ko-fi.')
      );
      const actions = el('div', 'ai-ce-kofi-actions');
      const link = el('a', 'ai-ce-kofi-link', '☕ Support or Request on Ko-fi ↗');
      link.href = KOFI_URL;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';

      const dismiss = el('button', 'ai-ce-kofi-dismiss', '✕');
      dismiss.type = 'button';
      dismiss.title = 'Dismiss support card';
      dismiss.onclick = () => {
        kofiDismissed = true;
        writePref(STORAGE_KEYS.kofiDismissed, true);
        renderFooter();
      };

      actions.append(link, dismiss);
      card.append(textBox, actions);
      footerArea.appendChild(card);
    } else {
      const mini = el('div', 'ai-ce-footer-mini');
      mini.appendChild(el('span', '', '100% local in your browser · Zero data collected'));
      const supportLink = el('a', '', '☕ Support or request features on Ko-fi ↗');
      supportLink.href = KOFI_URL;
      supportLink.target = '_blank';
      supportLink.rel = 'noopener noreferrer';
      mini.appendChild(supportLink);
      footerArea.appendChild(mini);
    }
  }

  function getFilteredMessages() {
    if (!convData) return [];
    const q = normalizeSearch(searchQuery.trim());
    return convData.messages.filter((m) => {
      if (m.role === 'user' && !includeUser) return false;
      if (m.role === 'assistant' && !includeAssistant) return false;
      if (q && !m.searchText.includes(q)) return false;
      return true;
    });
  }

  function renderBody() {
    if (!bodyArea || !convData) return;
    bodyArea.replaceChildren();

    titleEl.textContent = convData.title;
    subEl.replaceChildren();
    const badge = el('span', 'ai-ce-badge', convData.platform.name);
    badge.style.background = convData.platform.color;
    subEl.append(badge, el('span', '', '100% Local · Zero Data Collected'));

    const filtered = getFilteredMessages();
    const disabled = filtered.length === 0;
    [copyMdBtn, copyTxtBtn, dlMdBtn, dlTxtBtn, dlJsonBtn, dlHtmlBtn, addBundleBtn].forEach((b) => {
      if (b) b.disabled = disabled;
    });
    updateBundleUI();

    const words = filtered.reduce((acc, m) => acc + m.plain.split(/\s+/).filter(Boolean).length, 0);
    statsEl.textContent = `${filtered.length} of ${convData.messages.length} messages · ${words.toLocaleString('en-US')} words`;
    updateExportHelpUI();

    if (convData.messages.length === 0) {
      bodyArea.appendChild(
        el('div', 'ai-ce-empty', 'No messages detected on this page yet. Open a conversation and click "Refresh" once messages are visible.')
      );
      return;
    }

    if (filtered.length === 0) {
      bodyArea.appendChild(el('div', 'ai-ce-empty', 'No messages match your current search or role filter.'));
      return;
    }

    const list = el('div', 'ai-ce-list');
    const frag = document.createDocumentFragment();
    for (const m of filtered) {
      const box = el('div', `ai-ce-msg ${m.role}`);
      const head = el('div', 'ai-ce-msg-head');
      head.appendChild(
        el('span', 'ai-ce-role', `#${m.index} · ${m.role === 'user' ? 'User' : convData.platform.name}`)
      );

      const copyOne = el('button', 'ai-ce-msg-copy', 'Copy');
      copyOne.type = 'button';
      copyOne.onclick = async () => {
        const ok = await copyToClipboard(m.markdown);
        copyOne.textContent = ok ? 'Copied!' : 'Failed';
        setTimeout(() => { copyOne.textContent = 'Copy'; }, 1200);
      };
      head.appendChild(copyOne);

      const txt = el('div', 'ai-ce-msg-text', m.markdown);
      box.append(head, txt);
      frag.appendChild(box);
    }
    list.appendChild(frag);
    bodyArea.appendChild(list);
  }

  function flashButton(btn, label) {
    const orig = btn.textContent;
    btn.textContent = label;
    setTimeout(() => { btn.textContent = orig; }, 1400);
  }

  function buildModal() {
    if (backdrop) return;
    backdrop = el('div');
    backdrop.id = 'ai-ce-backdrop';
    backdrop.onclick = (e) => {
      if (e.target === backdrop) closeModal();
    };

    const modal = el('div');
    modal.id = 'ai-ce-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-label', 'AI Chat Exporter');

    const header = el('div', 'ai-ce-header');
    const titleBox = el('div');
    titleEl = el('h2', 'ai-ce-title', 'AI Chat Exporter');
    subEl = el('div', 'ai-ce-sub');
    titleBox.append(titleEl, subEl);
    const closeBtn = el('button', 'ai-ce-close', '✕');
    closeBtn.type = 'button';
    closeBtn.onclick = () => closeModal();
    header.append(titleBox, closeBtn);

    const toolbar = el('div', 'ai-ce-toolbar');
    searchInput = el('input', 'ai-ce-search');
    searchInput.type = 'search';
    searchInput.placeholder = 'Search inside this conversation...';
    searchInput.oninput = () => {
      searchQuery = searchInput.value;
      renderBody();
    };

    const mkCheck = (label, checked, onChange) => {
      const lbl = el('label', 'ai-ce-check');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = checked;
      cb.onchange = () => onChange(cb.checked);
      lbl.append(cb, document.createTextNode(label));
      return lbl;
    };

    const userChk = mkCheck('User', includeUser, (v) => { includeUser = v; renderBody(); });
    const asstChk = mkCheck('Assistant', includeAssistant, (v) => { includeAssistant = v; renderBody(); });
    const fmChk = mkCheck('YAML Frontmatter', withFrontmatter, (v) => {
      withFrontmatter = v;
      writePref(STORAGE_KEYS.yamlFrontmatter, v);
      updateExportHelpUI();
    });

    const refreshBtn = el('button', 'ai-ce-btn', 'Refresh');
    refreshBtn.type = 'button';
    refreshBtn.onclick = () => {
      convData = extractConversation();
      renderBody();
    };

    toolbar.append(searchInput, userChk, asstChk, fmChk, refreshBtn);

    const actions = el('div', 'ai-ce-actions');
    statsEl = el('div', 'ai-ce-stats', '');

    const btnGroup = el('div', 'ai-ce-btn-group');
    copyMdBtn = el('button', 'ai-ce-btn ai-ce-btn-primary', 'Copy MD');
    copyMdBtn.type = 'button';
    copyMdBtn.onclick = async () => {
      const msgs = getFilteredMessages();
      if (!msgs.length) return;
      const ok = await copyToClipboard(formatMarkdownExport(convData, msgs, withFrontmatter));
      flashButton(copyMdBtn, ok ? 'Copied!' : 'Failed');
    };

    copyTxtBtn = el('button', 'ai-ce-btn', 'Copy TXT');
    copyTxtBtn.type = 'button';
    copyTxtBtn.onclick = async () => {
      const msgs = getFilteredMessages();
      if (!msgs.length) return;
      const ok = await copyToClipboard(formatPlainExport(convData, msgs));
      flashButton(copyTxtBtn, ok ? 'Copied!' : 'Failed');
    };

    dlMdBtn = el('button', 'ai-ce-btn', '.md');
    dlMdBtn.type = 'button';
    dlMdBtn.onclick = () => {
      const msgs = getFilteredMessages();
      if (!msgs.length) return;
      downloadBlob(`${safeFilename(convData.title)}.md`, formatMarkdownExport(convData, msgs, withFrontmatter), 'text/markdown;charset=utf-8');
      flashButton(dlMdBtn, 'Saved');
    };

    dlTxtBtn = el('button', 'ai-ce-btn', '.txt');
    dlTxtBtn.type = 'button';
    dlTxtBtn.onclick = () => {
      const msgs = getFilteredMessages();
      if (!msgs.length) return;
      downloadBlob(`${safeFilename(convData.title)}.txt`, formatPlainExport(convData, msgs), 'text/plain;charset=utf-8');
      flashButton(dlTxtBtn, 'Saved');
    };

    dlJsonBtn = el('button', 'ai-ce-btn', '.json');
    dlJsonBtn.type = 'button';
    dlJsonBtn.onclick = () => {
      const msgs = getFilteredMessages();
      if (!msgs.length) return;
      downloadBlob(`${safeFilename(convData.title)}.json`, formatJsonExport(convData, msgs), 'application/json;charset=utf-8');
      flashButton(dlJsonBtn, 'Saved');
    };

    dlHtmlBtn = el('button', 'ai-ce-btn', '.html');
    dlHtmlBtn.type = 'button';
    dlHtmlBtn.onclick = () => {
      const msgs = getFilteredMessages();
      if (!msgs.length) return;
      downloadBlob(`${safeFilename(convData.title)}.html`, formatHtmlExport(convData, msgs), 'text/html;charset=utf-8');
      flashButton(dlHtmlBtn, 'Saved');
    };

    const bindHelp = (btn, kind) => {
      const show = () => {
        hoveredExportKind = kind;
        btn.title = getExportHelpInfo(kind).body;
        updateExportHelpUI();
      };
      btn.onmouseenter = show;
      btn.onfocus = show;
    };
    bindHelp(copyMdBtn, 'copy_md');
    bindHelp(copyTxtBtn, 'copy_txt');
    bindHelp(dlMdBtn, 'md');
    bindHelp(dlTxtBtn, 'txt');
    bindHelp(dlJsonBtn, 'json');
    bindHelp(dlHtmlBtn, 'html');

    btnGroup.onmouseleave = () => {
      hoveredExportKind = null;
      updateExportHelpUI();
    };
    btnGroup.append(copyMdBtn, copyTxtBtn, dlMdBtn, dlTxtBtn, dlJsonBtn, dlHtmlBtn);
    actions.append(statsEl, btnGroup);

    const helpBar = el('div', 'ai-ce-help-bar');
    helpTitleEl = el('div', 'ai-ce-help-title', '');
    helpBodyEl = el('div', '', '');
    helpBar.append(helpTitleEl, helpBodyEl);

    // Multi-Chat Bundle bar (collect multiple chats & export together)
    const bundleBar = el('div', 'ai-ce-bundle-bar');
    bundleLabelEl = el('span', '', '');
    const bundleBtns = el('div', 'ai-ce-btn-group');

    addBundleBtn = el('button', 'ai-ce-btn', '+ Add to Bundle');
    addBundleBtn.type = 'button';
    addBundleBtn.onclick = () => {
      const msgs = getFilteredMessages();
      if (!msgs.length || !convData) return;
      const list = loadBundle().filter((c) => c.url !== convData.url);
      list.push({
        title: convData.title,
        platform: convData.platform.name,
        url: convData.url,
        savedAt: new Date().toISOString(),
        messages: msgs.map(({ role, markdown, plain }) => ({ role, markdown, plain })),
      });
      saveBundle(list);
      updateBundleUI();
      flashButton(addBundleBtn, `Added (${list.length})`);
    };

    dlBundleMdBtn = el('button', 'ai-ce-btn', 'Bundle .md');
    dlBundleMdBtn.type = 'button';
    dlBundleMdBtn.onclick = () => {
      const md = exportBundleMarkdown();
      if (!md) return;
      downloadBlob(`ai-chats-bundle-${new Date().toISOString().slice(0, 10)}.md`, md, 'text/markdown;charset=utf-8');
      flashButton(dlBundleMdBtn, 'Saved');
    };

    dlBundleJsonBtn = el('button', 'ai-ce-btn', 'Bundle .json');
    dlBundleJsonBtn.type = 'button';
    dlBundleJsonBtn.onclick = () => {
      const list = loadBundle();
      if (!list.length) return;
      downloadBlob(`ai-chats-bundle-${new Date().toISOString().slice(0, 10)}.json`, JSON.stringify(list, null, 2), 'application/json;charset=utf-8');
      flashButton(dlBundleJsonBtn, 'Saved');
    };

    clearBundleBtn = el('button', 'ai-ce-btn', 'Clear');
    clearBundleBtn.type = 'button';
    clearBundleBtn.onclick = () => {
      saveBundle([]);
      updateBundleUI();
    };

    bindHelp(addBundleBtn, 'bundle_add');
    bindHelp(dlBundleMdBtn, 'bundle_md');
    bindHelp(dlBundleJsonBtn, 'bundle_json');
    bundleBtns.onmouseleave = () => { hoveredExportKind = null; updateExportHelpUI(); };

    bundleBtns.append(addBundleBtn, dlBundleMdBtn, dlBundleJsonBtn, clearBundleBtn);
    bundleBar.append(bundleLabelEl, bundleBtns);

    bodyArea = el('div', 'ai-ce-body');
    footerArea = el('div', 'ai-ce-footer');

    modal.append(header, toolbar, actions, helpBar, bundleBar, bodyArea, footerArea);
    backdrop.appendChild(modal);
    document.body.appendChild(backdrop);

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && backdrop.classList.contains('ai-ce-open')) {
        closeModal();
      }
    });

    renderFooter();
  }

  function openModal() {
    buildModal();
    convData = extractConversation();
    backdrop.classList.add('ai-ce-open');
    renderBody();
    setTimeout(() => { if (searchInput) searchInput.focus(); }, 60);
  }

  function closeModal() {
    if (backdrop) backdrop.classList.remove('ai-ce-open');
  }

  // ---------- Native Header & "..." Menu Placement ----------
  function mountHeaderExportButton() {
    const platform = detectPlatform();
    let anchorParent = null;
    let insertBeforeNode = null;

    if (platform.id === 'chatgpt') {
      const shareBtn =
        document.querySelector('header button[data-testid="share-chat-button"]') ||
        document.querySelector('header button[aria-label*="Share" i]') ||
        document.querySelector('header button[aria-label*="Compartilhar" i]');
      if (shareBtn && shareBtn.parentElement) {
        anchorParent = shareBtn.parentElement;
        insertBeforeNode = shareBtn;
      } else {
        const hdr = document.querySelector('main header, header#page-header, header');
        if (hdr && hdr.lastElementChild) {
          anchorParent = hdr.lastElementChild;
        }
      }
    } else if (platform.id === 'claude') {
      const hdr = document.querySelector('header');
      if (hdr && hdr.lastElementChild) {
        anchorParent = hdr.lastElementChild;
      }
    } else if (platform.id === 'gemini') {
      const topBar =
        document.querySelector('header .right-section') ||
        document.querySelector('top-bar-actions') ||
        document.querySelector('header');
      if (topBar) anchorParent = topBar;
    }

    if (!anchorParent) return false;

    let btn = document.getElementById('ai-ce-header-btn');
    if (!btn) {
      btn = el('button', 'ai-ce-header-btn');
      btn.id = 'ai-ce-header-btn';
      btn.type = 'button';
      btn.title = 'Export this conversation to Markdown, TXT, JSON, or printable HTML';
      btn.append(el('span', 'ai-ce-header-dot'), el('span', '', 'Export Chat'));
      btn.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        openModal();
      };
    }
    if (btn.parentElement !== anchorParent) {
      if (insertBeforeNode && insertBeforeNode.parentElement === anchorParent) {
        anchorParent.insertBefore(btn, insertBeforeNode);
      } else {
        anchorParent.appendChild(btn);
      }
    }
    return true;
  }

  function injectIntoOpenContextMenus() {
    const menus = document.querySelectorAll('[role="menu"]');
    menus.forEach((menu) => {
      if (menu.querySelector('.ai-ce-menu-item')) return;
      const txt = (menu.textContent || '').toLowerCase();
      // Only attach to conversation/chat menus (Rename / Share / Archive / Delete / Fixar / Compartilhar / Excluir)
      if (!/(share|rename|archive|delete|pin|compartilhar|renomear|arquivar|excluir|fixar|export)/i.test(txt)) {
        return;
      }
      const item = el('button', 'ai-ce-menu-item');
      item.type = 'button';
      item.setAttribute('role', 'menuitem');
      item.append(el('span', '', 'Export Chat'), el('span', 'ai-ce-menu-tag', 'MD · TXT · HTML'));
      item.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        // Close host menu via Escape before opening modal
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        setTimeout(() => openModal(), 30);
      };
      menu.appendChild(item);
    });
  }

  function syncPlacement() {
    const headerMounted = mountHeaderExportButton();
    if (launcher) {
      launcher.classList.toggle('ai-ce-visible', !headerMounted);
    }
  }

  function registerToolbarListener() {
    const api = typeof browser !== 'undefined' ? browser : (typeof chrome !== 'undefined' ? chrome : null);
    if (!api || !api.runtime || !api.runtime.onMessage) return;
    api.runtime.onMessage.addListener((msg) => {
      if (!msg || msg.type !== 'SAUDALABS_AI_OPEN') return undefined;
      openModal();
      return Promise.resolve({ opened: true });
    });
  }

  function init() {
    injectStyles();
    launcher = el('div');
    launcher.id = 'ai-ce-launcher';
    document.body.appendChild(launcher);
    renderLauncher();
    registerToolbarListener();
    syncPlacement();

    const obs = new MutationObserver(() => {
      injectIntoOpenContextMenus();
    });
    obs.observe(document.body, { childList: true, subtree: true });
    setInterval(syncPlacement, 1200);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
