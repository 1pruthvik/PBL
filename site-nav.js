(() => {
  const menu = document.getElementById('menu');
  const nav = document.getElementById('site-navigation');
  const statuses = document.querySelectorAll('[data-guard-status]');

  const closeMenu = ({ restoreFocus = false } = {}) => {
    if (!menu || !nav) return;
    nav.classList.remove('is-open');
    menu.setAttribute('aria-expanded', 'false');
    if (restoreFocus) menu.focus();
  };

  menu?.addEventListener('click', () => {
    const isOpen = menu.getAttribute('aria-expanded') !== 'true';
    menu.setAttribute('aria-expanded', String(isOpen));
    nav?.classList.toggle('is-open', isOpen);
  });

  nav?.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => closeMenu()));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && menu?.getAttribute('aria-expanded') === 'true') {
      closeMenu({ restoreFocus: true });
    }
  });
  window.addEventListener('resize', () => {
    if (window.matchMedia('(min-width: 761px)').matches) closeMenu();
  });

  if (statuses.length) {
    fetch('/api/health', { cache: 'no-store' })
      .then((response) => {
        if (!response.ok) throw new Error('health check failed');
        return response.json();
      })
      .then((health) => {
        if (typeof health.demo_guard_active !== 'boolean') throw new Error('guard status unavailable');
        const message = health.demo_guard_active ? 'Protection is on' : 'Protection is off';
        const state = health.demo_guard_active ? 'active' : 'off';
        statuses.forEach((node) => { node.textContent = message; node.dataset.state = state; });
      })
      .catch((error) => {
        const message = error instanceof TypeError ? 'Server is offline' : 'Protection status unavailable';
        const state = error instanceof TypeError ? 'offline' : 'off';
        statuses.forEach((node) => { node.textContent = message; node.dataset.state = state; });
      });
  }
})();
