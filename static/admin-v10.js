(()=>{
  const body=document.body;
  if(!body.classList.contains('smartops-v10')) return;


  // Sidebar scrim on tablet/mobile.
  const sidebar=document.querySelector('#sidebar');
  const scrim=document.querySelector('[data-sidebar-scrim]');
  const syncScrim=()=>scrim?.classList.toggle('open',!!sidebar?.classList.contains('open'));
  document.querySelector('[data-sidebar-toggle]')?.addEventListener('click',()=>setTimeout(syncScrim));
  scrim?.addEventListener('click',()=>{sidebar?.classList.remove('open');syncScrim()});
  sidebar?.querySelectorAll('a').forEach(a=>a.addEventListener('click',()=>{if(innerWidth<=900){sidebar.classList.remove('open');syncScrim()}}));

  // Command palette: Ctrl/Cmd + K, keyboard navigation, local filtering.
  const backdrop=document.querySelector('[data-command-backdrop]');
  const input=document.querySelector('[data-command-input]');
  const empty=document.querySelector('[data-command-empty]');
  const allItems=[...document.querySelectorAll('[data-command-item]')];
  let visibleItems=[...allItems], activeIndex=0;
  const paintActive=()=>{allItems.forEach(x=>x.classList.remove('keyboard-active'));visibleItems[activeIndex]?.classList.add('keyboard-active');visibleItems[activeIndex]?.scrollIntoView({block:'nearest'})};
  const filter=()=>{
    const q=(input?.value||'').trim().toLocaleLowerCase('vi');
    visibleItems=allItems.filter(item=>{
      const ok=!q||(item.dataset.search||'').toLocaleLowerCase('vi').includes(q)||(item.textContent||'').toLocaleLowerCase('vi').includes(q);
      item.hidden=!ok;return ok;
    });
    activeIndex=0; if(empty) empty.hidden=visibleItems.length>0; paintActive();
  };
  const openPalette=()=>{if(!backdrop)return;backdrop.hidden=false;backdrop.setAttribute('aria-hidden','false');backdrop.classList.add('open');document.body.style.overflow='hidden';setTimeout(()=>{input?.focus();input?.select();filter()},30)};
  const closePalette=()=>{if(!backdrop)return;backdrop.classList.remove('open');backdrop.setAttribute('aria-hidden','true');backdrop.hidden=true;document.body.style.overflow='';allItems.forEach(x=>x.classList.remove('keyboard-active'))};
  document.querySelector('[data-command-open]')?.addEventListener('click',openPalette);
  backdrop?.addEventListener('click',e=>{if(e.target===backdrop)closePalette()});
  input?.addEventListener('input',filter);
  window.addEventListener('keydown',e=>{
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();backdrop?.classList.contains('open')?closePalette():openPalette();return}
    if(!backdrop?.classList.contains('open')) return;
    if(e.key==='Escape'){e.preventDefault();closePalette()}
    if(e.key==='ArrowDown'){e.preventDefault();if(visibleItems.length){activeIndex=(activeIndex+1)%visibleItems.length;paintActive()}}
    if(e.key==='ArrowUp'){e.preventDefault();if(visibleItems.length){activeIndex=(activeIndex-1+visibleItems.length)%visibleItems.length;paintActive()}}
    if(e.key==='Enter'&&visibleItems[activeIndex]){e.preventDefault();visibleItems[activeIndex].click()}
  });

  // V10 dashboard chart: restrained grid, area and readable labels.
  const chart=document.querySelector('#revenueChart.chart-v10');
  if(chart){
    let series=[];try{series=JSON.parse(chart.dataset.series||'[]')}catch{}
    if(series.length){
      const w=760,h=240,pL=42,pR=18,pT=15,pB=28;
      const max=Math.max(...series.map(x=>Number(x.revenue)||0),1);
      const niceMax=Math.ceil(max/1000000/5)*5*1000000 || max;
      const xStep=series.length>1?(w-pL-pR)/(series.length-1):0;
      const points=series.map((row,i)=>({x:pL+i*xStep,y:pT+(h-pT-pB)*(1-(Number(row.revenue)||0)/niceMax),...row}));
      const line=points.map(pt=>`${pt.x},${pt.y}`).join(' ');
      const area=`${pL},${h-pB} ${line} ${points.at(-1)?.x||pL},${h-pB}`;
      const grid=[0,.25,.5,.75,1].map(fr=>{
        const y=pT+(h-pT-pB)*fr;const val=Math.round(niceMax*(1-fr)/1000000);
        return `<line x1="${pL}" x2="${w-pR}" y1="${y}" y2="${y}" class="chart-grid"/><text x="${pL-8}" y="${y+2.5}" text-anchor="end" class="chart-axis-label">${val}M</text>`;
      }).join('');
      const labels=points.map(pt=>`<text x="${pt.x}" y="${h-7}" text-anchor="middle" class="chart-label">${new Date(pt.day+'T00:00:00').toLocaleDateString('vi-VN',{day:'2-digit',month:'2-digit'})}</text>`).join('');
      const dots=points.map(pt=>`<circle cx="${pt.x}" cy="${pt.y}" r="4" class="chart-point"><title>${Number(pt.revenue||0).toLocaleString('vi-VN')}đ · ${pt.orders||0} đơn</title></circle>`).join('');
      chart.innerHTML=`<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><defs><linearGradient id="areaGradientV10" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#5c8d6d" stop-opacity=".22"/><stop offset="1" stop-color="#6d91ff" stop-opacity="0"/></linearGradient></defs>${grid}<polygon points="${area}" class="chart-area"/><polyline points="${line}" class="chart-line" fill="none"/>${dots}${labels}</svg>`;
    }
  }

  // Subtle card depth only on pointer devices.
  if(matchMedia('(pointer:fine)').matches&&!matchMedia('(prefers-reduced-motion: reduce)').matches){
    document.querySelectorAll('.metric-card,.secondary-metric').forEach(card=>{
      card.addEventListener('pointermove',e=>{const r=card.getBoundingClientRect();card.style.setProperty('--mx',`${e.clientX-r.left}px`);card.style.setProperty('--my',`${e.clientY-r.top}px`)});
    });
  }
})();
