(() => {
  const rowsHost = document.getElementById('displayRows');
  const orderInput = document.getElementById('productOrder');
  if (!rowsHost || !orderInput) return;

  const mode = document.getElementById('displayMode');
  const strategy = document.getElementById('smartStrategy');
  const strategyField = document.getElementById('strategyField');
  const pageSize = document.getElementById('pageSize');
  const maxVisible = document.getElementById('maxVisible');
  const soldout = document.getElementById('soldoutBehavior');
  const previewList = document.getElementById('previewList');
  const previewMeta = document.getElementById('previewMeta');
  const search = document.getElementById('displaySearch');
  const form = document.getElementById('catalogDisplayForm');
  const modeHelp = document.getElementById('modeHelp');
  const managerTitle = document.getElementById('managerTitle');
  const managerKicker = document.getElementById('managerKicker');
  const managerDescription = document.getElementById('managerDescription');
  const managerCard = document.getElementById('productManagerCard');
  const tableSummary = document.getElementById('tableSummary');
  const advancedToggle = document.getElementById('advancedToggle');
  const advancedSettings = document.getElementById('advancedSettings');
  let dragging = null;

  const rows = () => [...rowsHost.querySelectorAll('.display-row')];
  const vnd = n => new Intl.NumberFormat('vi-VN').format(Number(n || 0)) + 'đ';
  const checked = (row, name) => !!row.querySelector(`input[name="${name}"]`)?.checked;
  const stock = row => Number(row.dataset.stock || 0);
  const sale = row => Number(row.dataset.sale || 0);
  const sold7 = row => Number(row.dataset.sales7 || 0);
  const sold30 = row => Number(row.dataset.sales30 || 0);
  const isHot = row => Number(row.dataset.hot || 0) === 1;
  const isPinned = row => checked(row, 'pinned_product');
  const basePosition = row => Number(row.dataset.basePosition || 999999);
  const nameOf = row => row.dataset.name || '';

  function stockHealth(row) {
    const value = stock(row);
    if (value >= 10) return 3;
    if (value >= 5) return 2;
    if (value > 0) return 1;
    return 0;
  }

  function compareSmart(a, b) {
    const behavior = soldout?.value || 'push_bottom';

    if (behavior === 'push_bottom') {
      const diff = Number(stock(a) <= 0) - Number(stock(b) <= 0);
      if (diff) return diff;
    }

    const pinDiff = Number(!isPinned(a)) - Number(!isPinned(b));
    if (pinDiff) return pinDiff;

    const selected = strategy?.value || 'balanced';
    if (selected === 'best_selling') {
      return sold7(b) - sold7(a)
        || sold30(b) - sold30(a)
        || Number(!isHot(a)) - Number(!isHot(b))
        || stockHealth(b) - stockHealth(a)
        || sale(a) - sale(b)
        || nameOf(a).localeCompare(nameOf(b), 'vi');
    }
    if (selected === 'stock') {
      return stock(b) - stock(a)
        || Number(!isHot(a)) - Number(!isHot(b))
        || sold7(b) - sold7(a)
        || sale(a) - sale(b)
        || nameOf(a).localeCompare(nameOf(b), 'vi');
    }
    if (selected === 'price_low') {
      return sale(a) - sale(b)
        || sold7(b) - sold7(a)
        || stock(b) - stock(a)
        || nameOf(a).localeCompare(nameOf(b), 'vi');
    }
    if (selected === 'price_high') {
      return sale(b) - sale(a)
        || sold7(b) - sold7(a)
        || stock(b) - stock(a)
        || nameOf(a).localeCompare(nameOf(b), 'vi');
    }
    if (selected === 'name') {
      return nameOf(a).localeCompare(nameOf(b), 'vi')
        || sale(a) - sale(b);
    }

    return Number(!isHot(a)) - Number(!isHot(b))
      || sold7(b) - sold7(a)
      || sold30(b) - sold30(a)
      || stockHealth(b) - stockHealth(a)
      || sale(a) - sale(b)
      || nameOf(a).localeCompare(nameOf(b), 'vi');
  }

  function manualRows() {
    return [...rows()].sort(
      (a, b) => basePosition(a) - basePosition(b)
        || nameOf(a).localeCompare(nameOf(b), 'vi')
    );
  }

  function effectiveRows() {
    let list = rows().filter(row => checked(row, 'visible_product'));
    const behavior = soldout?.value || 'push_bottom';

    if (behavior === 'hide') {
      list = list.filter(row => stock(row) > 0);
    }

    if (mode?.value === 'manual') {
      list = [...list].sort(
        (a, b) => basePosition(a) - basePosition(b)
          || nameOf(a).localeCompare(nameOf(b), 'vi')
      );
      if (behavior === 'push_bottom') {
        const inStock = list.filter(row => stock(row) > 0);
        const outStock = list.filter(row => stock(row) <= 0);
        list = [...inStock, ...outStock];
      }
    } else {
      list = [...list].sort(compareSmart);
    }

    const limit = Math.max(0, Number(maxVisible?.value || 0));
    if (limit) list = list.slice(0, limit);
    return list;
  }

  function writeOrderInput() {
    orderInput.value = JSON.stringify(rows().map(row => row.dataset.productId));
  }

  function writeManualPositions() {
    rows().forEach((row, index) => {
      row.dataset.basePosition = String(index + 1);
    });
    writeOrderInput();
  }

  function reorderManager() {
    if (mode?.value === 'manual') {
      manualRows().forEach(row => rowsHost.appendChild(row));
      return;
    }

    const list = [...rows()].sort((a, b) => {
      const visibleDiff = Number(!checked(a, 'visible_product')) - Number(!checked(b, 'visible_product'));
      if (visibleDiff) return visibleDiff;
      return compareSmart(a, b);
    });
    list.forEach(row => rowsHost.appendChild(row));
  }

  function updateRanks(effective) {
    const rank = new Map(effective.map((row, index) => [row.dataset.productId, index + 1]));
    rows().forEach(row => {
      const label = row.querySelector('.position-number');
      if (!label) return;
      const value = rank.get(row.dataset.productId);
      label.textContent = value ? String(value).padStart(2, '0') : '—';
      row.classList.toggle('is-outside-limit', !value && checked(row, 'visible_product'));
    });
  }

  function updateModeUI() {
    const manual = mode?.value === 'manual';

    rows().forEach(row => {
      row.draggable = manual;
      row.classList.toggle('manual-draggable', manual);
    });

    managerCard?.classList.toggle('mode-manual', manual);
    managerCard?.classList.toggle('mode-smart', !manual);

    if (strategy) strategy.disabled = manual;
    strategyField?.classList.toggle('is-disabled', manual);

    if (manual) {
      if (modeHelp) modeHelp.textContent = 'Bạn kéo đúng thứ tự mong muốn. Rule hết hàng vẫn có thể đẩy sản phẩm xuống cuối tạm thời.';
      if (managerKicker) managerKicker.textContent = 'THỨ TỰ THỦ CÔNG';
      if (managerTitle) managerTitle.textContent = 'Danh sách hiển thị';
      if (managerDescription) managerDescription.textContent = 'Kéo thả sản phẩm để quyết định thứ tự trên bot. Các rule hết hàng vẫn được áp dụng.';
    } else {
      if (modeHelp) modeHelp.textContent = 'SmartOps tự rank; bạn chỉ ghim ngoại lệ cần ưu tiên.';
      if (managerKicker) managerKicker.textContent = 'THỨ TỰ ƯU TIÊN SẢN PHẨM';
      if (managerTitle) managerTitle.textContent = 'Danh sách hiển thị';
      if (managerDescription) managerDescription.textContent = 'SmartOps tự xếp theo dữ liệu thật. Bạn chỉ cần ghim sản phẩm quan trọng hoặc ẩn sản phẩm không muốn bán.';
    }
  }

  function updatePreview() {
    updateModeUI();
    reorderManager();

    const list = effectiveRows();
    updateRanks(list);
    writeOrderInput();

    const size = Math.max(1, Number(pageSize?.value || 4));
    const totalPages = Math.max(1, Math.ceil(list.length / size));

    if (previewMeta) previewMeta.textContent = `${list.length} sản phẩm · ${size} sản phẩm / trang`;
    if (tableSummary) tableSummary.textContent = `Hiển thị ${list.length} / ${rows().length} sản phẩm`;

    if (previewList) {
      previewList.innerHTML = list.slice(0, size).map((row, index) => {
        const name = row.querySelector('.display-product b')?.textContent?.trim() || 'Sản phẩm';
        return `<div class="preview-product"><span>${String(index + 1).padStart(2, '0')}</span><div><b>${escapeHtml(name)}</b><small>${vnd(sale(row))} · Kho ${stock(row)}</small></div></div>`;
      }).join('') || '<div class="display-empty">Không có sản phẩm để hiển thị.</div>';
    }
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>'"]/g, ch => ({
      '&':'&amp;',
      '<':'&lt;',
      '>':'&gt;',
      "'":'&#39;',
      '"':'&quot;'
    }[ch]));
  }

  rowsHost.addEventListener('dragstart', event => {
    if (mode?.value !== 'manual') {
      event.preventDefault();
      return;
    }
    const row = event.target.closest('.display-row');
    if (!row) return;
    dragging = row;
    row.classList.add('dragging');
    event.dataTransfer.effectAllowed = 'move';
  });

  rowsHost.addEventListener('dragend', () => {
    rows().forEach(row => row.classList.remove('dragging', 'drag-over'));
    if (mode?.value === 'manual') writeManualPositions();
    dragging = null;
    updatePreview();
  });

  rowsHost.addEventListener('dragover', event => {
    if (mode?.value !== 'manual') return;
    event.preventDefault();
    const target = event.target.closest('.display-row');
    if (!dragging || !target || target === dragging) return;

    rows().forEach(row => row.classList.remove('drag-over'));
    target.classList.add('drag-over');

    const rect = target.getBoundingClientRect();
    const before = event.clientY < rect.top + rect.height / 2;
    rowsHost.insertBefore(dragging, before ? target : target.nextSibling);
  });

  rowsHost.addEventListener('change', event => {
    if (event.target.matches('input[name="visible_product"]')) {
      const label = event.target.closest('.visibility-switch')?.querySelector('em');
      if (label) label.textContent = event.target.checked ? 'Hiện' : 'Ẩn';
      updatePreview();
      return;
    }

    if (event.target.matches('input[name="pinned_product"]')) {
      const row = event.target.closest('.display-row');
      row?.classList.toggle('is-pinned', event.target.checked);
      updatePreview();
    }
  });

  [strategy, pageSize, soldout].filter(Boolean).forEach(
    el => el.addEventListener('change', updatePreview)
  );

  mode?.addEventListener('change', () => {
    if (mode.value === 'manual') {
      manualRows().forEach(row => rowsHost.appendChild(row));
    }
    updatePreview();
  });

  maxVisible?.addEventListener('input', updatePreview);

  search?.addEventListener('input', () => {
    const q = search.value.trim().toLowerCase();
    rows().forEach(row => {
      row.classList.toggle('is-filtered', !!q && !nameOf(row).includes(q));
    });
  });

  document.getElementById('showAllBtn')?.addEventListener('click', () => {
    rows().forEach(row => {
      const input = row.querySelector('input[name="visible_product"]');
      if (input) input.checked = true;
      const label = row.querySelector('.visibility-switch em');
      if (label) label.textContent = 'Hiện';
    });
    updatePreview();
  });

  document.getElementById('hideAllBtn')?.addEventListener('click', () => {
    rows().forEach(row => {
      const input = row.querySelector('input[name="visible_product"]');
      if (input) input.checked = false;
      const label = row.querySelector('.visibility-switch em');
      if (label) label.textContent = 'Ẩn';
    });
    updatePreview();
  });

  document.getElementById('categorySwitcher')?.addEventListener('change', event => {
    window.location.href = `/admin/catalog-display?category=${encodeURIComponent(event.target.value)}`;
  });

  advancedToggle?.addEventListener('click', () => {
    if (!advancedSettings) return;
    const opening = advancedSettings.hidden;
    advancedSettings.hidden = !opening;
    advancedToggle.setAttribute('aria-expanded', opening ? 'true' : 'false');
  });

  form?.addEventListener('submit', () => {
    if (mode?.value === 'manual') writeManualPositions();
    else writeOrderInput();
  });

  updatePreview();
})();