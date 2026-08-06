(() => {
  const rowsHost = document.getElementById('displayRows');
  const orderInput = document.getElementById('productOrder');
  if (!rowsHost || !orderInput) return;

  const mode = document.getElementById('displayMode');
  const pageSize = document.getElementById('pageSize');
  const maxVisible = document.getElementById('maxVisible');
  const soldout = document.getElementById('soldoutBehavior');
  const previewList = document.getElementById('previewList');
  const previewMeta = document.getElementById('previewMeta');
  const search = document.getElementById('displaySearch');
  const form = document.getElementById('catalogDisplayForm');
  const modeHelp = document.getElementById('modeHelp');
  let dragging = null;

  const rows = () => [...rowsHost.querySelectorAll('.display-row')];
  const vnd = n => new Intl.NumberFormat('vi-VN').format(Number(n || 0)) + 'đ';

  function updateOrder() {
    const list = rows();
    list.forEach((row, index) => {
      const label = row.querySelector('.position-number');
      if (label) label.textContent = String(index + 1).padStart(2, '0');
    });
    orderInput.value = JSON.stringify(list.map(row => row.dataset.productId));
  }

  function effectiveRows() {
    let list = rows().filter(row => row.querySelector('input[name="visible_product"]')?.checked);
    const behavior = soldout?.value || 'push_bottom';
    if (behavior === 'hide') list = list.filter(row => Number(row.dataset.stock || 0) > 0);
    if (mode?.value === 'auto') {
      list = [...list].sort((a,b) => {
        if (behavior === 'push_bottom') {
          const stockDiff = Number(Number(a.dataset.stock||0)<=0) - Number(Number(b.dataset.stock||0)<=0);
          if (stockDiff) return stockDiff;
        }
        return Number(a.dataset.defaultOrder||999999)-Number(b.dataset.defaultOrder||999999)
          || Number(a.dataset.sale||0)-Number(b.dataset.sale||0)
          || (a.dataset.name||'').localeCompare(b.dataset.name||'', 'vi');
      });
    } else if (mode?.value === 'hybrid' && behavior === 'push_bottom') {
      const inStock = list.filter(row => Number(row.dataset.stock||0) > 0);
      const outStock = list.filter(row => Number(row.dataset.stock||0) <= 0);
      list = [...inStock, ...outStock];
    }
    const limit = Math.max(0, Number(maxVisible?.value || 0));
    if (limit) list = list.slice(0, limit);
    return list;
  }

  function updatePreview() {
    const list = effectiveRows();
    const size = Math.max(1, Number(pageSize?.value || 4));
    const totalPages = Math.max(1, Math.ceil(list.length / size));
    previewMeta.textContent = `${list.length} sản phẩm · Trang 1/${totalPages}`;
    previewList.innerHTML = list.slice(0, size).map((row, index) => {
      const name = row.querySelector('.display-product b')?.textContent?.trim() || 'Sản phẩm';
      const sale = Number(row.dataset.sale || 0);
      const stock = Number(row.dataset.stock || 0);
      return `<div class="preview-product"><span>${String(index+1).padStart(2,'0')}</span><div><b>${escapeHtml(name)}</b><small>${vnd(sale)} · Kho ${stock}</small></div></div>`;
    }).join('') || '<div class="display-empty">Không có sản phẩm để hiển thị.</div>';
    const help = {
      hybrid: 'Vị trí bạn kéo là gốc; kho hết chỉ thay đổi vị trí hiển thị tạm thời.',
      manual: 'Bot giữ đúng thứ tự bạn đặt. Tồn kho không tự thay đổi thứ tự.',
      auto: 'SmartOps tự xếp theo trạng thái kho và thứ tự nguồn; kéo thả chỉ lưu vị trí dự phòng.'
    };
    if (modeHelp) modeHelp.textContent = help[mode?.value] || help.hybrid;
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
  }

  rowsHost.addEventListener('dragstart', event => {
    const row = event.target.closest('.display-row');
    if (!row) return;
    dragging = row;
    row.classList.add('dragging');
    event.dataTransfer.effectAllowed = 'move';
  });
  rowsHost.addEventListener('dragend', () => {
    rows().forEach(row => row.classList.remove('dragging','drag-over'));
    dragging = null;
    updateOrder(); updatePreview();
  });
  rowsHost.addEventListener('dragover', event => {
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
    }
  });

  [mode,pageSize,maxVisible,soldout].filter(Boolean).forEach(el => el.addEventListener('change', updatePreview));
  maxVisible?.addEventListener('input', updatePreview);
  search?.addEventListener('input', () => {
    const q = search.value.trim().toLowerCase();
    rows().forEach(row => row.classList.toggle('is-filtered', !!q && !(row.dataset.name||'').includes(q)));
  });
  document.getElementById('showAllBtn')?.addEventListener('click', () => { rows().forEach(row => { const c=row.querySelector('input[name="visible_product"]'); if(c)c.checked=true; }); rowsHost.dispatchEvent(new Event('change',{bubbles:true})); updatePreview(); });
  document.getElementById('hideAllBtn')?.addEventListener('click', () => { rows().forEach(row => { const c=row.querySelector('input[name="visible_product"]'); if(c)c.checked=false; }); updatePreview(); });
  document.getElementById('categorySwitcher')?.addEventListener('change', event => { window.location.href = `/admin/catalog-display?category=${encodeURIComponent(event.target.value)}`; });
  form?.addEventListener('submit', updateOrder);
  updateOrder(); updatePreview();
})();
