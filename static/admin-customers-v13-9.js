(function(){
  const modal = document.getElementById('walletQuickModal');
  const form = document.getElementById('walletQuickForm');
  if(!modal || !form) return;

  const amount = document.getElementById('walletQuickAmountDisplay');
  const signed = document.getElementById('walletQuickAmountSigned');
  const requestId = document.getElementById('walletQuickRequestId');
  const currentNode = document.getElementById('walletQuickCurrentBalance');
  const afterNode = document.getElementById('walletQuickAfterValue');
  const deltaNode = document.getElementById('walletQuickDeltaValue');
  const afterWrap = document.getElementById('walletQuickPreviewAfter');
  const avatar = document.getElementById('walletQuickAvatar');
  const nameNode = document.getElementById('walletQuickCustomerName');
  const metaNode = document.getElementById('walletQuickCustomerMeta');
  const submitBtn = document.getElementById('walletQuickSubmit');
  let currentBalance = 0;

  const money = n => new Intl.NumberFormat('vi-VN').format(Math.round(n)) + 'đ';
  const delta = n => (n > 0 ? '+' : n < 0 ? '−' : '±') + new Intl.NumberFormat('vi-VN').format(Math.abs(Math.round(n))) + 'đ';
  const mode = () => form.querySelector('input[name="adjust_mode"]:checked')?.value || 'plus';

  function sync(){
    const raw = Math.max(0, parseInt(amount.value || '0', 10) || 0);
    const value = mode() === 'minus' ? -raw : raw;
    signed.value = raw ? String(value) : '';
    currentNode.textContent = money(currentBalance);
    afterNode.textContent = money(currentBalance + value);
    deltaNode.textContent = delta(value);
    afterWrap.classList.toggle('is-plus', value > 0);
    afterWrap.classList.toggle('is-minus', value < 0);
    if(submitBtn){
      submitBtn.textContent = mode() === 'minus' ? 'Xác nhận trừ tiền' : 'Xác nhận cộng tiền';
    }
  }

  function openModal(btn){
    const name = btn.dataset.customerName || 'Khách hàng';
    const username = btn.dataset.customerUsername || '';
    const id = btn.dataset.customerId || '';
    currentBalance = Number(btn.dataset.customerBalance || 0);
    form.action = btn.dataset.balanceAction || '#';
    form.reset();
    form.querySelector('input[value="plus"]').checked = true;
    amount.value = '';
    signed.value = '';
    if(requestId){
      const entropy = (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : Math.random().toString(36).slice(2);
      requestId.value = 'wallet-' + Date.now() + '-' + entropy;
    }
    avatar.textContent = (name.trim().charAt(0) || 'K').toUpperCase();
    nameNode.textContent = name;
    metaNode.textContent = (username ? '@' + username + ' · ' : '') + id;
    modal.hidden = false;
    document.body.classList.add('wallet-modal-open');
    sync();
    requestAnimationFrame(() => amount.focus());
  }

  function closeModal(){
    modal.hidden = true;
    document.body.classList.remove('wallet-modal-open');
  }

  document.querySelectorAll('[data-wallet-open]').forEach(btn => btn.addEventListener('click', () => openModal(btn)));
  modal.querySelectorAll('[data-wallet-close]').forEach(btn => btn.addEventListener('click', closeModal));
  form.querySelectorAll('input[name="adjust_mode"]').forEach(input => input.addEventListener('change', sync));
  amount.addEventListener('input', sync);
  form.querySelectorAll('[data-amount]').forEach(btn => btn.addEventListener('click', () => {
    amount.value = btn.dataset.amount || '';
    sync();
    amount.focus();
  }));
  form.addEventListener('submit', e => {
    sync();
    if(!signed.value){
      e.preventDefault();
      amount.focus();
    }
  });
  document.addEventListener('keydown', e => {
    if(e.key === 'Escape' && !modal.hidden) closeModal();
  });
})();
