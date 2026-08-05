(function(){
  const form = document.getElementById('walletAdjustForm');
  if(!form) return;
  const amountInput = document.getElementById('displayAmountInput');
  const effectiveInput = document.getElementById('effectiveAmountInput');
  const presetButtons = form.querySelectorAll('[data-amount]');
  const getMode = () => (form.querySelector('input[name="adjust_mode"]:checked') || {}).value || 'plus';
  const syncValue = () => {
    const raw = Math.max(0, parseInt(amountInput.value || '0', 10) || 0);
    const signed = getMode() === 'minus' ? -raw : raw;
    effectiveInput.value = raw ? String(signed) : '';
  };
  amountInput.addEventListener('input', syncValue);
  form.querySelectorAll('input[name="adjust_mode"]').forEach(el => el.addEventListener('change', syncValue));
  presetButtons.forEach(btn => btn.addEventListener('click', () => {
    amountInput.value = btn.getAttribute('data-amount') || '';
    syncValue();
    amountInput.focus();
  }));
  form.addEventListener('submit', (e) => {
    syncValue();
    if(!effectiveInput.value){
      e.preventDefault();
      amountInput.focus();
    }
  });
})();
