/* Top-layer explanations: hover/focus to preview, click to pin. */
(() => {
 let active = null;
 document.querySelectorAll('[data-personal-explanation-trigger]').forEach(button => {
  const panel = document.getElementById(button.getAttribute('aria-controls'));
  if (!panel || !panel.showPopover) return;
  let pinned = false, timer, restoringFocus = false;
  const place = () => {
   if (!panel.matches(':popover-open')) return;
   const rect = button.getBoundingClientRect(), height = panel.offsetHeight, width = panel.offsetWidth;
   const top = rect.bottom + 8 + height <= innerHeight - 12 ? rect.bottom + 8 : Math.max(12, rect.top - height - 8);
   panel.style.left = `${Math.max(12, Math.min(rect.left, innerWidth - width - 12))}px`;
   panel.style.top = `${Math.max(12, Math.min(top, innerHeight - height - 12))}px`;
  };
  const close = (restore = false) => {
   clearTimeout(timer);pinned = false;
   if (panel.matches(':popover-open')) panel.hidePopover();
   button.setAttribute('aria-expanded', 'false');
   if (active?.panel === panel) active = null;
   if (restore) {restoringFocus = true;button.focus({preventScroll:true});restoringFocus = false;}
  };
  const show = () => {
   clearTimeout(timer);
   if (active?.panel !== panel) active?.close();
   if (!panel.matches(':popover-open')) panel.showPopover();
   button.setAttribute('aria-expanded', 'true');active = {panel, close};place();
  };
  const leave = () => { clearTimeout(timer);timer = setTimeout(() => { if (!pinned && !panel.contains(document.activeElement) && document.activeElement !== button) close(); }, 180); };
  button.addEventListener('pointerenter', event => { if (event.pointerType === 'mouse') show(); });
  button.addEventListener('pointerleave', leave);
  button.addEventListener('focus', () => { if (!restoringFocus) show(); });
  button.addEventListener('blur', leave);
  button.addEventListener('click', () => { if (pinned) close();else {show();pinned = true;} });
  panel.addEventListener('pointerenter', () => clearTimeout(timer));
  panel.addEventListener('pointerleave', leave);
  panel.addEventListener('focusout', leave);
  panel.querySelector('[data-explanation-close]').addEventListener('click', () => close(true));
  document.addEventListener('pointerdown', event => { if (!panel.contains(event.target) && !button.contains(event.target)) close(); });
  window.addEventListener('resize', place);
  window.addEventListener('scroll', place, {passive:true, capture:true});
  new ResizeObserver(place).observe(panel);
 });
 document.addEventListener('keydown', event => { if (event.key === 'Escape' && active) { event.preventDefault();active.close(true); } });
})();
