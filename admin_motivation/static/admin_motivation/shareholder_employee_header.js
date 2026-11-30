/* A clipped header mirror follows page scroll; only the source table scrolls. */
(() => {
 document.querySelectorAll('[data-shareholder-employee-table]').forEach(table => {
  const viewport = table.parentElement;
  const head = table.tHead;
  if (!head) return;
  const floating = document.createElement('div');
  floating.className = 'sh-employee-floating';
  floating.setAttribute('aria-hidden', 'true');
  floating.hidden = true;
  table.closest('.sh-page').append(floating);
  const copy = table.cloneNode(false);
  copy.removeAttribute('data-shareholder-employee-table');
  copy.removeAttribute('id');
  copy.append(head.cloneNode(true));
  copy.querySelectorAll('[id],[name]').forEach(el => { el.removeAttribute('id'); el.removeAttribute('name'); });
  floating.append(copy);
  let pending = false;
  function update() {
   pending = false;
   const frame = viewport.getBoundingClientRect();
   const rect = table.getBoundingClientRect();
   const header = head.getBoundingClientRect();
   const active = frame.width > 0 && header.height > 0 && frame.top < 0 && rect.bottom > 0;
   floating.hidden = !active;
   if (!active) return;
   Object.assign(floating.style, {
    left: frame.left + viewport.clientLeft + 'px',
    top: Math.min(0, rect.bottom - header.height) + 'px',
    width: viewport.clientWidth + 'px', height: header.height + 'px'
   });
   copy.style.width = rect.width + 'px';
   copy.style.transform = `translateX(${-viewport.scrollLeft}px)`;
   [...head.rows[0].cells].forEach((cell, index) => {
    const target = copy.tHead.rows[0].cells[index];
    const width = cell.getBoundingClientRect().width + 'px';
    Object.assign(target.style, { width, minWidth: width, maxWidth: width });
    if (!index) { target.style.transform = `translateX(${viewport.scrollLeft}px)`; target.style.zIndex = '3'; }
   });
  }
  function schedule() { if (!pending) { pending = true; requestAnimationFrame(update); } }
  window.addEventListener('scroll', schedule, { passive: true, capture: true });
  window.addEventListener('resize', schedule);
  new ResizeObserver(schedule).observe(table);
  new ResizeObserver(schedule).observe(viewport);
  document.fonts?.ready.then(schedule);
  schedule();
 });
})();
