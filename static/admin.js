(() => {
  const html = document.documentElement;
  const body = document.body;
  const sidebar = document.querySelector('#sidebar');
  const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;

  // Safety reset for blocking layers. Browsers may restore DOM state from the
  // back-forward cache; a stale modal/backdrop must never freeze SmartOps.
  const resetBlockingLayers = () => {
    document.querySelectorAll('[data-command-backdrop],[data-dialog-backdrop]').forEach((layer) => {
      layer.classList.remove('open');
      layer.hidden = true;
      layer.setAttribute('aria-hidden', 'true');
    });
    const creditModal = document.getElementById('creditModal');
    if (creditModal) {
      creditModal.classList.remove('show');
      creditModal.hidden = true;
      creditModal.setAttribute('aria-hidden', 'true');
    }
    document.querySelector('[data-sidebar-scrim]')?.classList.remove('open');
    sidebar?.classList.remove('open');
    body.classList.remove('modal-open');
    body.style.overflow = '';
  };
  resetBlockingLayers();
  window.addEventListener('pageshow', (event) => { if (event.persisted) resetBlockingLayers(); });

  // Sidebar / responsive behavior
  document.querySelector('[data-sidebar-toggle]')?.addEventListener('click', () => {
    sidebar?.classList.toggle('open');
  });
  document.querySelectorAll('.nav-item').forEach((link) => {
    link.addEventListener('click', () => {
      if (window.innerWidth <= 780) sidebar?.classList.remove('open');
    });
  });

  // Notices and clickable rows
  document.querySelectorAll('.notice button').forEach((button) => {
    button.addEventListener('click', () => button.parentElement?.remove());
  });
  document.querySelectorAll('.click-row').forEach((row) => {
    row.addEventListener('click', (event) => {
      if (event.target.closest('a,button,form,input,select,textarea,label')) return;
      if (row.dataset.href) window.location.href = row.dataset.href;
    });
  });

  // Confirm dialog
  const backdrop = document.querySelector('[data-dialog-backdrop]');
  const dialogForm = document.querySelector('[data-dialog-form]');
  const reasonInput = document.querySelector('[data-dialog-reason-input]');
  const closeDialog = () => { if (!backdrop) return; backdrop.classList.remove('open'); backdrop.hidden = true; backdrop.setAttribute('aria-hidden','true'); };

  document.querySelectorAll('[data-confirm-action]').forEach((button) => {
    button.addEventListener('click', () => {
      if (!dialogForm || !reasonInput || !backdrop) return;
      dialogForm.action = button.dataset.confirmAction || '';
      document.querySelector('[data-dialog-title]').textContent =
        button.dataset.confirmTitle || 'Xác nhận thao tác';
      document.querySelector('[data-dialog-text]').textContent =
        button.dataset.confirmText || '';
      reasonInput.style.display = button.dataset.requireReason === '1' ? 'block' : 'none';
      reasonInput.value = '';
      backdrop.hidden = false; backdrop.setAttribute('aria-hidden','false'); backdrop.classList.add('open');
    });
  });
  document.querySelector('[data-dialog-cancel]')?.addEventListener('click', closeDialog);
  backdrop?.addEventListener('click', (event) => {
    if (event.target === backdrop) closeDialog();
  });
  dialogForm?.addEventListener('submit', (event) => {
    if (!reasonInput || reasonInput.style.display === 'none') return;
    if (reasonInput.value.trim().length < 3) {
      event.preventDefault();
      reasonInput.focus();
      return;
    }
    dialogForm.querySelector('[data-dialog-reason]').value = reasonInput.value.trim();
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    sidebar?.classList.remove('open');
    closeDialog();
  });

  // Auto logout after 30 minutes without activity.
  let idleTimer;
  const resetIdle = () => {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      const form = document.createElement('form');
      form.method = 'post';
      form.action = '/logout';
      document.body.appendChild(form);
      form.submit();
    }, 30 * 60 * 1000);
  };
  ['click', 'keydown', 'mousemove', 'scroll', 'touchstart'].forEach((eventName) => {
    window.addEventListener(eventName, resetIdle, { passive: true });
  });
  resetIdle();

  // Revenue chart
  const chart = document.querySelector('#revenueChart');
  if (chart) {
    let series = [];
    try {
      series = JSON.parse(chart.dataset.series || '[]');
    } catch {
      series = [];
    }
    if (series.length > 0) {
      const width = 720;
      const height = 230;
      const padding = 28;
      const max = Math.max(...series.map((item) => Number(item.revenue || 0)), 1);
      const denominator = Math.max(1, series.length - 1);
      const points = series.map((item, index) => ({
        ...item,
        x: padding + (index * (width - padding * 2)) / denominator,
        y: height - padding - (Number(item.revenue || 0) / max) * (height - padding * 2),
      }));
      const line = points.map((point) => `${point.x},${point.y}`).join(' ');
      const area = `${padding},${height - padding} ${line} ${width - padding},${height - padding}`;
      const labels = points.map((point) => {
        const date = new Date(`${point.day}T00:00:00`).toLocaleDateString('vi-VN', {
          day: '2-digit',
          month: '2-digit',
        });
        return `<text x="${point.x}" y="${height - 5}" text-anchor="middle" class="chart-label">${date}</text>`;
      }).join('');
      const dots = points.map((point) => (
        `<circle cx="${point.x}" cy="${point.y}" r="4" class="chart-point">` +
        `<title>${Number(point.revenue || 0).toLocaleString('vi-VN')}đ · ${point.orders || 0} đơn</title>` +
        '</circle>'
      )).join('');
      chart.innerHTML = `
        <svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none">
          <defs>
            <linearGradient id="areaGradient" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stop-color="var(--brand)" stop-opacity=".22"/>
              <stop offset="1" stop-color="var(--brand)" stop-opacity="0"/>
            </linearGradient>
          </defs>
          <polygon points="${area}" class="chart-area"/>
          <polyline points="${line}" class="chart-line"/>
          ${dots}${labels}
        </svg>`;
    }
  }

  // Visual reveal and pointer glow
  if (body.classList.contains('smartops-v95')) {
    body.classList.add('fx-ready');
    const revealItems = [
      ...document.querySelectorAll('.kpi,.card,.table-card,.content-hero,.section-toolbar,.hero-row'),
    ];
    revealItems.forEach((element, index) => {
      element.classList.add('fx-reveal');
      if (reduceMotion) {
        element.classList.add('fx-visible');
        return;
      }
      setTimeout(() => element.classList.add('fx-visible'), Math.min(index * 28, 260));
    });

    if (!reduceMotion) {
      document.querySelectorAll('.card,.kpi').forEach((element) => {
        element.addEventListener('pointermove', (event) => {
          const rect = element.getBoundingClientRect();
          element.style.setProperty('--mx', `${event.clientX - rect.left}px`);
          element.style.setProperty('--my', `${event.clientY - rect.top}px`);
        });
      });
      document.querySelectorAll('.btn.primary').forEach((button) => {
        button.addEventListener('pointerdown', (event) => {
          const rect = button.getBoundingClientRect();
          const diameter = Math.max(rect.width, rect.height);
          const ripple = document.createElement('span');
          ripple.className = 'ui-ripple';
          ripple.style.width = ripple.style.height = `${diameter / 4}px`;
          ripple.style.left = `${event.clientX - rect.left}px`;
          ripple.style.top = `${event.clientY - rect.top}px`;
          button.appendChild(ripple);
          setTimeout(() => ripple.remove(), 600);
        });
      });
    }
  }

  // Header elevation on scroll
  const topbar = document.querySelector('.topbar');
  const syncTopbar = () => topbar?.classList.toggle('is-scrolled', window.scrollY > 8);
  window.addEventListener('scroll', syncTopbar, { passive: true });
  syncTopbar();

  // Prevent duplicate form submissions when server/network is slow.
  if (body.classList.contains('smartops-v10')) {
    document.querySelectorAll('form').forEach((form) => {
      form.addEventListener('submit', (event) => {
        if (form.matches('[data-dialog-form]') || form.dataset.allowRepeat === '1') return;
        if (form.dataset.submitting === '1') {
          event.preventDefault();
          return;
        }
        form.dataset.submitting = '1';
        const button = event.submitter || form.querySelector('button[type="submit"],button:not([type])');
        if (!button) return;
        button.disabled = true;
        button.classList.add('is-loading');
        const label = button.dataset.loadingText || 'Đang xử lý…';
        button.innerHTML = `<span class="button-spinner" aria-hidden="true"></span><span>${label}</span>`;
      });
    });
  }
})();
