(() => {
  'use strict';
  const chart = document.getElementById('revenueChart');
  if (!chart) return;

  const tooltip = document.createElement('div');
  tooltip.className = 'smartops-chart-tooltip';
  tooltip.setAttribute('role', 'status');
  tooltip.setAttribute('aria-live', 'polite');
  document.body.appendChild(tooltip);

  const hide = () => tooltip.classList.remove('is-visible');
  const showFor = (point, event) => {
    const label = point.querySelector('title')?.textContent?.trim();
    if (!label) return hide();
    tooltip.textContent = label;
    tooltip.classList.add('is-visible');
    const pad = 14;
    const w = tooltip.offsetWidth || 120;
    const h = tooltip.offsetHeight || 30;
    const x = Math.min(window.innerWidth - w - 10, event.clientX + pad);
    const y = Math.max(10, event.clientY - h - pad);
    tooltip.style.left = `${x}px`;
    tooltip.style.top = `${y}px`;
  };

  chart.addEventListener('pointermove', (event) => {
    const point = event.target.closest?.('.chart-point');
    if (!point || !chart.contains(point)) return hide();
    showFor(point, event);
  });
  chart.addEventListener('pointerleave', hide);
  chart.addEventListener('pointerdown', hide);
})();
