(() => {
 document.querySelector('[data-user-groups-expand]')?.addEventListener('click', () => document.querySelectorAll('.user-catalog-group').forEach(group => group.open=true));
 document.querySelector('[data-user-groups-collapse]')?.addEventListener('click', () => document.querySelectorAll('.user-catalog-group').forEach(group => group.open=false));
 document.querySelectorAll('select[name="sb_account"]').forEach(select => {
  const search = document.createElement('input');
  search.type = 'search';
  search.placeholder = 'Поиск по ФИО или логину';
  search.setAttribute('aria-label', search.placeholder);
  const options = Array.from(select.options).slice(1);
  search.addEventListener('input', () => {
   const query = search.value.trim().toLocaleLowerCase('ru');
   const found = options.filter(option => option.text.toLocaleLowerCase('ru').includes(query));
   select.replaceChildren(select.options[0], ...found);
   select.selectedIndex = found.length === 1 ? 1 : 0;
   select.options[0].text = found.length ? 'Выберите сотрудника' : 'Нет совпадений';
  });
  const label = document.createElement("label");
  label.className = "access-field";
  label.textContent = "Поиск";
  label.append(search);
  select.parentElement.before(label);
 });
 const button = document.getElementById('ad-find');
 if (!button) return;
 const query = document.getElementById('ad-query'), status = document.getElementById('ad-status'), results = document.getElementById('ad-results');
 let pending;
 button.addEventListener('click', async () => {
  pending?.abort(); const controller = new AbortController(); pending = controller; results.replaceChildren();
  if (query.value.trim().length < 3) { status.textContent = 'Введите не менее трёх символов.'; return; }
  status.textContent = 'Поиск в домене…'; button.disabled = true;
  const timeout = setTimeout(() => controller.abort(), 150000);
  const startedQuery = query.value;
  try {
   const url = new URL(button.dataset.url, location.origin); url.searchParams.set('q', query.value.trim());
   const selectedDomain = document.getElementById('ad-domain')?.value;
   if (selectedDomain) url.searchParams.set('domain', selectedDomain);
   const started = Date.now();
   let data;
   while (true) {
    const response = await fetch(url, {credentials: 'same-origin', signal: controller.signal});
    data = await response.json();
    if (pending !== controller) return;
    if (!response.ok) { status.textContent = data.error || 'Поиск недоступен.'; return; }
    if (!data.pending) break;
    if (controller.signal.aborted) throw new DOMException('Aborted', 'AbortError');
    status.textContent = `${data.message} Ожидание: ${Math.floor((Date.now() - started) / 1000)} с.`;
    await new Promise(resolve => setTimeout(resolve, 1500));
   }
   if (query.value !== startedQuery || selectedDomain !== domain?.value) return;
   const similar = data.users.some(user => user.match === 'similar');
   if (!data.users.length) {
    status.textContent = 'Совпадений нет. Проверьте написание фамилии и домен или введите точный логин.';
   } else if (similar) {
    status.textContent = 'Точных совпадений нет. Похожие ФИО показаны ниже. Сверьте имя и логин перед выбором.';
   } else {
    status.textContent = 'Выберите сотрудника, затем назначьте роль и сохраните карточку.';
   }
   data.users.forEach(user => {
    const item = document.createElement('button'); item.type = 'button'; item.className = 'user-ad-result'; item.textContent = user.full_name || user.username;
    const login = document.createElement('small'); login.textContent = user.username; item.append(login);
    if (user.match) {
     const hint = document.createElement('small');
     hint.textContent = user.match === 'latin' ? 'Совпадение по латинице' : 'Похожее ФИО';
     item.append(hint);
    }
    item.addEventListener('click', () => {
     const loginField = document.getElementById('id_username');
     if (loginField.value && loginField.value.toLowerCase() !== user.username.toLowerCase()) document.getElementById('id_report_author').value = '';
     loginField.value = user.username;
     const parts = (user.full_name || '').trim().split(/\s+/);
     document.getElementById('id_last_name').value = parts.shift() || '';
     document.getElementById('id_first_name').value = parts.join(' ');
     document.getElementById('id_last_name').dispatchEvent(new Event('input', {bubbles: true}));
     document.getElementById('id_password1').value = ''; document.getElementById('id_password2').value = '';
     status.textContent = 'Сотрудник выбран. Назначьте роль и доступ к отчётам, затем нажмите «Добавить пользователя».';
    }); results.append(item);
   });
  } catch (error) { if (pending !== controller) return; status.textContent = error.name === 'AbortError' ? 'AD не ответила вовремя. Можно указать DOMAIN\\login вручную и назначить права.' : 'Поиск AD недоступен. Проверьте соединение с сервером.'; }
  finally { clearTimeout(timeout); if (pending === controller) button.disabled = false; }
 });
 const domain = document.getElementById('ad-domain'), domainStatus = document.getElementById('ad-domain-status');
 const clearResults = () => {
  pending?.abort();
  pending = null;
  button.disabled = false;
  results.replaceChildren();
  status.textContent = '';
 };
 query.addEventListener('input', clearResults);
 domain?.addEventListener('change', clearResults);
 let domainsLoaded = false;
 domain?.closest('details').addEventListener('toggle', async () => {
  if (!domain.closest('details').open || domainsLoaded) return;
  domainsLoaded = true; domainStatus.textContent = 'Определяем домены AD и доверенные домены…';
  try {
   const started = Date.now();
   while (true) {
    const response = await fetch(domain.dataset.url, {credentials: 'same-origin'});
    const data = await response.json();
    if (!response.ok) { domainStatus.textContent = data.error; domainsLoaded = false; return; }
    if (data.pending) {
     if (Date.now() - started > 150000) throw new Error('timeout');
     await new Promise(resolve => setTimeout(resolve, 1500)); continue;
    }
    const previous = domain.value.toLowerCase();
    domain.replaceChildren(...data.domains.map(item => { const option = document.createElement('option'); option.value = item.name; option.textContent = item.dns ? `${item.name} · ${item.dns}` : item.name; option.selected = item.name.toLowerCase() === previous; return option; }));
    domainStatus.textContent = `Доменов: ${data.domains.length}. Выберите домен сотрудника. Можно также указать DOMAIN\\login в поиске.`;
    break;
   }
  } catch (error) { domainStatus.textContent = 'Не удалось получить домены AD. Основной домен остаётся доступен.'; domainsLoaded = false; }
 });
 query.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); button.click(); } });
})();
