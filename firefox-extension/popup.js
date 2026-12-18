(() => {
  'use strict';
  const api = typeof browser !== 'undefined' ? browser : chrome;
  if (!api || !api.tabs) return;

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
