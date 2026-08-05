(() => {
  const stage = document.querySelector('[data-hero-stage]');
  if (!stage || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const cards = [...stage.querySelectorAll('[data-hero-card]')];
  const baseTransforms = [
    'rotate(-4deg) translateZ(0)',
    'rotate(2deg) translateZ(16px)',
    'rotate(4deg) translateZ(8px)'
  ];
  stage.addEventListener('pointermove', (event) => {
    const rect = stage.getBoundingClientRect();
    const nx = ((event.clientX - rect.left) / rect.width - .5) * 2;
    const ny = ((event.clientY - rect.top) / rect.height - .5) * 2;
    cards.forEach((card, index) => {
      const depth = index === 1 ? 3.2 : 2.1;
      const tx = nx * depth;
      const ty = ny * depth;
      card.style.transform = `${baseTransforms[index] || ''} translate3d(${tx.toFixed(2)}px,${ty.toFixed(2)}px,0)`;
    });
  }, {passive:true});
  stage.addEventListener('pointerleave', () => {
    cards.forEach((card, index) => { card.style.transform = baseTransforms[index] || ''; });
  });
})();
