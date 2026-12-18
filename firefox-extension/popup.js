// Toolbar popup: translates its own text, then asks the active tab to open the export dialog.
// If the tab isn't a supported chat site, the popup simply stays open and shows its tips.
(() => {
  'use strict';
  const api = typeof browser !== 'undefined' ? browser : chrome;
  if (!api || !api.tabs) return;

  // Fill every [data-i18n] element; **double asterisks** mark bold text.
  document.querySelectorAll('[data-i18n]').forEach((node) => {
    const text = api.i18n.getMessage(node.getAttribute('data-i18n'));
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

  api.tabs.query({ active: true, currentWindow: true }).then((tabs) => {
    const tab = tabs && tabs[0];
    if (!tab || !tab.id) return;
    api.tabs.sendMessage(tab.id, { type: 'SAUDALABS_AI_OPEN' }).then((resp) => {
      if (resp && resp.opened) {
        window.close();
      } else if (resp && resp.reason) {
        const box = document.getElementById('statusBox');
        if (box) box.textContent = resp.reason;
      }
    }).catch(() => {});
  }).catch(() => {});
})();
