(() => {
 const root = document.getElementById('manager-detail-report');
 if (!root) return;
 const premiumSchema=root.hasAttribute('data-premium-schema');
 const metricCount=Number(root.dataset.metricCount)||20;
 const forecastColumns=Number(root.dataset.forecastColumns)||0;
 const viewport = document.getElementById('manager-detail-scroll');
 const topScroll = document.getElementById('manager-detail-scroll-top');
 const syncScrollSize = () => {
  if (!viewport.clientWidth) return;
  topScroll.hidden = viewport.scrollWidth <= viewport.clientWidth;
  topScroll.firstElementChild.style.width = `${viewport.scrollWidth + topScroll.clientWidth - viewport.clientWidth}px`;
  topScroll.scrollLeft = viewport.scrollLeft;
 };
 topScroll.addEventListener('scroll', () => {
  if (Math.abs(viewport.scrollLeft - topScroll.scrollLeft) > 1) viewport.scrollLeft = topScroll.scrollLeft;
 });
 viewport.addEventListener('scroll', () => {
  if (Math.abs(topScroll.scrollLeft - viewport.scrollLeft) > 1) topScroll.scrollLeft = viewport.scrollLeft;
 });
 const scrollObserver = new ResizeObserver(syncScrollSize);
 const stickyHeader = root.querySelector('.manager-sticky-header');
 const headerObserver = new ResizeObserver(() => root.style.setProperty('--manager-header-height', stickyHeader.getBoundingClientRect().height + 'px'));
 headerObserver.observe(stickyHeader);
 scrollObserver.observe(viewport);
 scrollObserver.observe(root.querySelector('.report-period-header'));
 syncScrollSize();
 const panel = document.getElementById('manager-detail-panel');
 const cards = document.querySelectorAll('[data-manager-open]');
 const syncCards = () => cards.forEach(card => card.setAttribute('aria-expanded', String(panel.open && card.dataset.managerOpen === panel.dataset.currency)));
 cards.forEach(card => card.addEventListener('click', () => {
  if (card.dataset.managerOpen === panel.dataset.currency) {
   panel.open = true;
   syncCards();
   panel.scrollIntoView({behavior: 'smooth', block: 'start'});
  } else {
   const form = document.getElementById('native-report-filters');
   form.elements.currency.value = card.dataset.managerOpen;
   let flag = form.querySelector('input[name=details]');
   if (!flag) { flag = document.createElement('input'); flag.type = 'hidden'; flag.name = 'details'; form.appendChild(flag); }
   flag.value = '1';
   form.requestSubmit(form.querySelector('button[name=run]'));
  }
 }));
 panel.addEventListener('toggle', syncCards);
 syncCards();
 const nodes = JSON.parse(document.getElementById('manager-detail-tree').textContent);
 const target = document.getElementById('manager-detail-nodes');
 const thresholds = JSON.parse(document.getElementById('manager-plan-thresholds')?.textContent || '[]');
 function markExecution(cell, value, period) {
  if (value == null) return;
  const threshold = Number(thresholds[period] ?? .8);
  cell.classList.add(Number(value) >= threshold ? 'percent-good' : 'percent-low');
 }
 const extra = document.getElementById('manager-detail-extra');
 const showUnallocated = document.getElementById('manager-show-unallocated');
 showUnallocated?.addEventListener('change', () => {
  document.querySelectorAll('[data-manager-unallocated]').forEach(row => row.hidden = !showUnallocated.checked);
 });
 const expanded = {segments: false, motivation: false, 'period-input': false};
 const periodToggles = [...document.querySelectorAll('[data-manager-period-toggle]')];
 const hiddenPeriods = new Set();
 const money = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 0});
 const percent = new Intl.NumberFormat('ru-RU', {minimumFractionDigits: 2, maximumFractionDigits: 2});
 function create(node) {
  const parent = document.createElement(node.children.length ? 'details' : 'div');
  parent.className = node.children.length ? 'native-division-node' : 'native-division-leaf';
  if (node.unallocated) { parent.dataset.managerUnallocated = ''; parent.hidden = !showUnallocated?.checked; }
  const row = node.children.length ? document.createElement('summary') : parent;
  row.classList.add('division-report-grid');
  row.style.setProperty('--level', node.level);
  const label = document.createElement('span'); label.className = 'native-label'; label.textContent = node.unallocated ? 'Не распределено по сотрудникам' : node.label; row.appendChild(label);
  node.values.forEach((block, blockIndex) => block.forEach((value, index) => {
   const cell = document.createElement('span'); cell.className = 'report-number';
   if (!premiumSchema && index >= 18 && index < 20 && blockIndex < node.values.length - 1) cell.classList.add('manager-period-bonus');
   if (!premiumSchema && index === 18 && root.dataset.showCatchup === 'false') cell.hidden = true;
   if (index === 16) cell.classList.add('motivation-execution');
   cell.dataset.managerPeriod = blockIndex;
   if (blockIndex < node.values.length - 1 && index === (premiumSchema || forecastColumns ? metricCount - 1 : 17)) cell.classList.add('manager-period-end');
   cell.classList.toggle('manager-period-hidden', hiddenPeriods.has(blockIndex));
   cell.textContent = value == null ? '—' : index < 5 || index === 12 || index === 16 ? percent.format(Number(value) * 100) + '%' : money.format(Number(value));
   if (index === 12 || index === 16) markExecution(cell, value, blockIndex);
   if (index < 5) { cell.dataset.managerExtra = ''; cell.hidden = !extra.checked; }
   else if (index < 10) { cell.dataset.managerSegments = ''; cell.hidden = !expanded.segments; }
   else if (index === 10 || index === 11) { cell.dataset.managerPeriodInput = ''; cell.hidden = !expanded['period-input']; }
   else if (index === 14 || index === 15) { cell.dataset.managerMotivation = ''; cell.hidden = !expanded.motivation; }
   if (index === 11 || index === 12 || index === 16) {
    const button = document.createElement('button'); button.type = 'button'; button.className = 'division-metric-toggle';
    button.dataset.managerReveal = index === 11 ? 'segments' : index === 12 ? 'period-input' : 'motivation';
    button.setAttribute('aria-expanded', String(expanded[button.dataset.managerReveal]));
    button.textContent = cell.textContent; cell.textContent = ''; cell.appendChild(button);
   }
   row.appendChild(cell);
  }));
  if (node.children.length) {
   parent.appendChild(row); const children = document.createElement('div'); parent.appendChild(children);
   let loaded = false;
   parent._load = () => { if (!loaded) { loaded = true; node.children.forEach(child => children.appendChild(create(child))); } };
   parent.addEventListener('toggle', () => { if (parent.open) parent._load(); });
  }
  return parent;
 }
 root.querySelectorAll('.division-report-grid').forEach(row => {
  [...row.children].slice(1).forEach((cell, index) => {
   const heading = row.classList.contains('report-period-header');
   const period = heading ? index : Math.floor(index / metricCount);
   cell.dataset.managerPeriod = period;
   if (cell.hasAttribute('data-plan-ratio')) markExecution(cell, cell.dataset.planRatio, period);
   if (period < periodToggles.length && (heading || index % metricCount === (premiumSchema || forecastColumns ? metricCount - 1 : 17))) cell.classList.add('manager-period-end');
  });
 });
 periodToggles.forEach(toggle => toggle.addEventListener('change', () => {
  const index = Number(toggle.dataset.managerPeriodToggle);
  if (toggle.checked) hiddenPeriods.delete(index); else hiddenPeriods.add(index);
  root.querySelectorAll('[data-manager-period="' + index + '"]').forEach(cell => cell.classList.toggle('manager-period-hidden', !toggle.checked));
  root.style.setProperty('--report-blocks', periodToggles.length - hiddenPeriods.size + 1);
 }));
 nodes.forEach(node => target.appendChild(create(node)));
 const expandTree = (maxDepth = Infinity) => {
  const expand = (element, depth) => {
   if (depth >= maxDepth) return;
   element._load?.(); element.open = true;
   [...element.children].forEach(child => child.querySelectorAll(':scope > details').forEach(item => expand(item, depth + 1)));
  };
  target.querySelectorAll(':scope > details').forEach(element => expand(element, 0));
 };
 expandTree(2);
 document.getElementById('manager-detail-expand').addEventListener('click', () => expandTree());
 document.getElementById('manager-detail-collapse').addEventListener('click', () => target.querySelectorAll('details').forEach(element => element.open = false));
 const updateColumns = () => {
  root.style.setProperty('--report-columns', 6 + forecastColumns + (expanded['period-input'] ? 2 : 0) + (extra.checked ? 5 : 0) + (expanded.segments ? 5 : 0) + (expanded.motivation ? 2 : 0));
  root.classList.toggle('manager-expanded-columns', extra.checked || Object.values(expanded).some(Boolean));
 };
 root.addEventListener('click', event => {
  const button = event.target.closest('[data-manager-reveal]');
  if (!button) return;
  event.preventDefault(); event.stopPropagation();
  const kind = button.dataset.managerReveal; expanded[kind] = !expanded[kind];
  root.querySelectorAll('[data-manager-' + kind + ']').forEach(cell => cell.hidden = !expanded[kind]);
  root.querySelectorAll('[data-manager-reveal="' + kind + '"]').forEach(item => item.setAttribute('aria-expanded', String(expanded[kind])));
  updateColumns();
 });
 extra.addEventListener('change', () => {
  updateColumns();
  root.querySelectorAll('[data-manager-extra]').forEach(cell => cell.hidden = !extra.checked);
 });
})();
