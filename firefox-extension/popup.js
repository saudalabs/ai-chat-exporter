// Toolbar popup: translates its own text, then asks the active tab to open the export dialog.
// If the tab isn't a supported chat site, the popup simply stays open and shows its tips.
(() => {
  'use strict';
  const api = typeof browser !== 'undefined' ? browser : chrome;
  if (!api || !api.tabs) return;

  // Fill every [data-i18n] element; **double asterisks** mark bold text.
  const i18n = globalThis.SAUDALABS_I18N;
  const fillTexts = () => document.querySelectorAll('[data-i18n]').forEach((node) => {
    const text = i18n.getMessage(node.getAttribute('data-i18n'));
    if (!text) return;
    node.replaceChildren();
    text.split('**').forEach((part, i) => {
      if (i % 2) {
        const strong = document.createElement('strong');
        strong.textContent = part;
        node.appendChild(strong);
      } else {
        node.appendChild(document.createTextNode(part));
      }
    });
  });
  fillTexts();
  i18n.onChange(fillTexts);
  document.querySelector('.foot').append(i18n.picker());

  // Sites where the content script runs; used to decide whether a silent popup deserves a hint.
  const SUPPORTED = /^https:\/\/(chatgpt\.com|chat\.openai\.com|claude\.ai|gemini\.google\.com|grok\.com|www\.perplexity\.ai)\/|^https:\/\/x\.com\/i\/grok/;
  const hint = (tab) => {
    // tab.url is readable here because the popup was opened by the user (activeTab).
    if (!tab.url || !SUPPORTED.test(tab.url)) return;
    const box = document.getElementById('statusBox');
    if (box) box.textContent = i18n.getMessage('ai_popup_reload') || 'Reload this tab and try again.';
  };

  api.tabs.query({ active: true, currentWindow: true }).then((tabs) => {
    const tab = tabs && tabs[0];
    if (!tab || !tab.id) return;
    api.tabs.sendMessage(tab.id, { type: 'SAUDALABS_AI_OPEN' }).then((resp) => {
      if (resp && resp.opened) {
        window.close();
      } else if (resp && resp.reason) {
        const box = document.getElementById('statusBox');
        if (box) box.textContent = resp.reason;
      } else {
        hint(tab);
      }
    }).catch(() => hint(tab));
  }).catch(() => {});
})();
