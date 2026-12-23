(() => {
  const notice = document.getElementById('order-notice');
  const error = document.getElementById('sync-error');
  const panel = document.getElementById('live-orders');
  const merchant = notice.dataset.role === 'merchant';
  const title = document.title;
  let latest = Number(panel?.querySelector('[data-order]')?.dataset.order || 0);
  let previous;
  let timer;
  let busy = false;
  let stopped = false;

  function stop() {
    stopped = true;
    notice.hidden = true;
    document.title = title;
    error.textContent = '登入狀態已變更，請重新載入頁面。';
    if (panel) panel.hidden = true;
  }

  async function get(url) {
    const response = await fetch(url, {
      cache: 'no-store', redirect: 'manual', signal: AbortSignal.timeout(10000)
    });
    if (response.status === 401 || response.type === 'opaqueredirect') {
      stop();
      throw new Error('Session expired');
    }
    if (!response.ok) throw new Error('Order sync failed');
    return response;
  }

  function announce(orders) {
    let message = '';
    if (merchant) {
      const newest = orders[0]?.id || 0;
      if (newest > latest && (previous !== undefined || panel)) {
        message = '收到新訂單 #' + newest;
      } else if (orders.some(o => o.payment_status === 'paid' && o.preparation_status === 'pending')) {
        message = '有已付款訂單等待接單';
      }
      latest = Math.max(latest, newest);
    } else {
      const ready = orders.filter(o => o.preparation_status === 'ready');
      if (ready.length) {
        message = '可以取餐了！' + ready.map(o => o.name + ' #' + o.id).join('、');
      }
    }
    notice.querySelector('span').textContent = message;
    notice.hidden = !message;
    document.title = message ? '【' + message + '】' + title : title;
  }

  async function sync() {
    if (busy || stopped) return;
    busy = true;
    clearTimeout(timer);
    try {
      const data = await (await get(notice.dataset.url)).json();
      if (String(data.user) !== notice.dataset.user) return stop();
      const version = JSON.stringify([data.latest, data.orders]);
      if (previous !== version) {
        if (panel) {
          // Reuse server-rendered forms, leaving cart, navigation and inputs intact.
          const html = await (await get(location.href)).text();
          const page = new DOMParser().parseFromString(html, 'text/html');
          if (page.getElementById('order-notice')?.dataset.user !== notice.dataset.user) return stop();
          const next = page.getElementById('live-orders');
          // Restore only the same order and field if the action is still available.
          let focus;
          for (const input of panel.querySelectorAll('[name="minutes"], [name="pickup_code"]')) {
            const replacement = next.querySelector(
              `form[action="${input.form.getAttribute('action')}"] [name="${input.name}"]`
            );
            if (!replacement) continue;
            if (input.value !== input.defaultValue || input === document.activeElement) {
              replacement.value = input.value;
            }
            if (input === document.activeElement) focus = replacement;
          }
          panel.replaceChildren(...next.childNodes);
          focus?.focus({preventScroll: true});
        }
        announce(data.orders);
        previous = version;
      }
      error.textContent = '';
    } catch {
      if (!stopped) error.textContent = '暫時無法更新訂單，正在重新連線…';
    } finally {
      busy = false;
      if (!stopped) timer = setTimeout(sync, 3000);
    }
  }

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) sync();
  });
  window.addEventListener('pageshow', sync);
  sync();
})();
