(()=>{
  const body=document.body;if(!body.classList.contains('pricing-studio-v95'))return;
  const reduce=window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  body.classList.add('fx-ready');requestAnimationFrame(()=>requestAnimationFrame(()=>body.classList.add('fx-visible')));
  if(!reduce){
    document.querySelectorAll('.kpi').forEach(card=>card.addEventListener('pointermove',e=>{const r=card.getBoundingClientRect();card.style.setProperty('--mx',`${e.clientX-r.left}px`);card.style.setProperty('--my',`${e.clientY-r.top}px`)}));
    document.querySelectorAll('.kpi-value').forEach(el=>{const raw=el.textContent.trim().replace(/[.,\s]/g,'');if(!/^\d+$/.test(raw))return;const target=Number(raw);if(!target||target>999999)return;const t0=performance.now(),dur=500;const tick=t=>{const p=Math.min(1,(t-t0)/dur),e=1-Math.pow(1-p,3);el.textContent=Math.round(target*e).toLocaleString('vi-VN');if(p<1)requestAnimationFrame(tick)};requestAnimationFrame(tick)});
  }
})();
