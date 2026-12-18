(() => {
 document.querySelector('[data-user-groups-expand]')?.addEventListener('click', () => document.querySelectorAll('.user-catalog-group').forEach(group => group.open=true));
 document.querySelector('[data-user-groups-collapse]')?.addEventListener('click', () => document.querySelectorAll('.user-catalog-group').forEach(group => group.open=false));
 document.querySelectorAll('select[name="sb_account"]').forEach(select => {
  const section = select.closest('details');
  const label = select.parentElement;
  const search = document.createElement('input');
  const list = document.createElement('div');
  list.id = section.id + '-employees';
  list.className = 'sb-results';
  list.setAttribute('role', 'listbox');
  list.setAttribute('aria-label', 'Сотрудники');
  list.hidden = true;
  search.type = 'search';
  search.placeholder = 'Поиск по ФИО или логину';
  search.autocomplete = 'off';
  search.required = true;
  search.setAttribute('role', 'combobox');
  search.setAttribute('aria-autocomplete', 'list');
  search.setAttribute('aria-controls', list.id);
  search.setAttribute('aria-expanded', 'false');
  const normalize = value => value.toLowerCase().replaceAll('ё', 'е');
  const accounts = Array.from(select.options).slice(1).map(option => ({
   option, key: normalize(option.text)
  }));
  let active = -1;
  function close() {
   list.hidden = true;
   search.setAttribute('aria-expanded', 'false');
   search.removeAttribute('aria-activedescendant');
   active = -1;
  }
  function choose(option) {
   select.value = option.value;
   search.value = option.text;
   search.setCustomValidity('');
   close();
  }
  function show() {
   const words = select.value ? [] : normalize(search.value.trim()).split(/\s+/);
   const matches = accounts.filter(({key}) => words.every(word => key.includes(word)));
   close();
   list.replaceChildren(...matches.map(({option}) => {
    const row = document.createElement('div');
    row.id = list.id + '-' + option.value;
    row.setAttribute('role', 'option');
    row.textContent = option.text;
    row.addEventListener('mousedown', event => event.preventDefault());
    row.addEventListener('click', () => choose(option));
    return row;
   }));
   if (!matches.length) list.textContent = 'Нет совпадений';
   list.hidden = false;
   search.setAttribute('aria-expanded', 'true');
  }
  search.addEventListener('focus', () => { search.select(); show(); });
  search.addEventListener('click', () => { if (list.hidden) show(); });
  search.addEventListener('blur', close);
  search.addEventListener('input', () => {
   select.value = '';
   search.setCustomValidity('Выберите сотрудника из списка');
   show();
  });
  search.addEventListener('keydown', event => {
   if (event.key === 'Escape' && !list.hidden) {
    event.preventDefault();
    close();
   } else if (event.key === 'Enter') {
    event.preventDefault();
    if (!list.hidden && (active >= 0 || list.childElementCount === 1))
     list.children[Math.max(0, active)].click();
   } else if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
    event.preventDefault();
    if (list.hidden) show();
    const rows = list.children;
    if (!rows.length) return;
    if (active >= 0) rows[active].setAttribute('aria-selected', 'false');
    active = event.key === 'ArrowDown' ? (active + 1) % rows.length : (active <= 0 ? rows.length : active) - 1;
    rows[active].setAttribute('aria-selected', 'true');
    search.setAttribute('aria-activedescendant', rows[active].id);
    rows[active].scrollIntoView({block:'nearest'});
   }
  });
  select.required = false;
  select.hidden = true;
  select.style.display = 'none';
  select.before(search);
  label.htmlFor = search.id = section.id + '-search';
  const wrapper = document.createElement('div');
  wrapper.className = 'sb-picker';
  label.before(wrapper);
  wrapper.append(label, list);
  if (select.value) choose(select.selectedOptions[0]);
 });
 const mailButton = document.getElementById('ad-email');
 const login = document.getElementById('id_username');
 const email = document.getElementById('id_email');
 const mailStatus = document.getElementById('ad-email-status');
 let mailRequest, importedEmail = '';
 function updateMailButton() {
  if (!mailButton) return;
  mailRequest?.abort();
  mailRequest = null;
  mailButton.disabled = false;
  mailButton.hidden = !login.value.includes('\\') || Boolean(email.value.trim());
  mailStatus.textContent = '';
 }
 async function loadEmail() {
  if (!mailButton || mailButton.hidden || mailButton.disabled) return;
  const username = login.value.trim();
  const controller = new AbortController();
  mailRequest = controller;
  mailButton.disabled = true;
  mailStatus.textContent = 'Запрашиваем почту из AD…';
  try {
   const response = await fetch(mailButton.dataset.url, {
    method: 'POST', credentials: 'same-origin', signal: controller.signal,
    body: new URLSearchParams({username, csrfmiddlewaretoken: email.form.elements.csrfmiddlewaretoken.value})
   });
   const data = await response.json();
   if (controller !== mailRequest || login.value.trim() !== username || email.value.trim()) return;
   if (!response.ok || !data.email) {
    mailStatus.textContent = data.error || 'Почта недоступна. Введите адрес вручную.';
    return;
   }
   email.value = data.email;
   email.dispatchEvent(new Event('input', {bubbles: true}));
   importedEmail = data.email;
   mailStatus.textContent = 'Адрес получен из AD. Проверьте его и сохраните карточку.';
  } catch (error) {
   if (controller === mailRequest) mailStatus.textContent = 'Не удалось получить почту. Введите адрес вручную.';
  } finally {
   if (controller === mailRequest) mailButton.disabled = false;
  }
 }
 if (mailButton) {
  updateMailButton();
  mailButton.addEventListener('click', loadEmail);
  email.addEventListener('input', () => { importedEmail = ''; updateMailButton(); });
  login.addEventListener('input', () => {
   if (importedEmail) email.value = '';
   importedEmail = '';
   updateMailButton();
  });
 }
 const button = document.getElementById('ad-find');
 if (!button) return;
 const query = document.getElementById('ad-query'), status = document.getElementById('ad-status'), results = document.getElementById('ad-results');
 const domain = document.getElementById('ad-domain'), domainStatus = document.getElementById('ad-domain-status');
 const all = document.getElementById('ad-all'), stop = document.getElementById('ad-stop');
 let pending;
 function allDomainsAvailable() { return domain.options.length > 1 && !/[\\@]/.test(query.value); }
 function updateButtons() {
  button.disabled = Boolean(pending);
  stop.hidden = !pending;
  all.hidden = Boolean(pending) || !allDomainsAvailable();
 }
 function cancel() {
  pending?.abort();
  pending = null;
  updateButtons();
 }
 function clearResults() {
  cancel();
  results.replaceChildren();
  status.textContent = '';
 }
 stop.addEventListener('click', () => {
  cancel();
  status.textContent = 'Поиск остановлен. Найдено записей: ' + results.childElementCount;
 });
 async function lookup(name, term, signal, progress) {
  const url = new URL(button.dataset.url, location.origin);
  url.searchParams.set('q', term);
  url.searchParams.set('domain', name);
  const started = Date.now();
  while (!signal.aborted) {
   const response = await fetch(url, {credentials: 'same-origin', signal});
   const data = await response.json();
   if (!response.ok) throw new Error(data.error || 'Поиск недоступен.');
   if (!data.pending) return data;
   progress(data.message + ' Ожидание: ' + Math.floor((Date.now() - started) / 1000) + ' с.');
   await new Promise(resolve => setTimeout(resolve, 1500));
  }
 }
 async function search(everywhere) {
  clearResults();
  const term = query.value.trim();
  if (term.length < 3) { status.textContent = 'Введите не менее трёх символов.'; return; }
  const names = [domain.value];
  if (everywhere && !/[\\@]/.test(term)) {
   for (const option of domain.options) if (!names.includes(option.value)) names.push(option.value);
  }
  const controller = new AbortController();
  pending = controller;
  updateButtons();
  const total = names.length, failed = [], seen = new Set();
  let checked = 0;
  function progress() {
   const errors = failed.length ? ' Недоступны: ' + failed.join(', ') + '.' : '';
   status.textContent = 'Проверено доменов: ' + checked + ' из ' + total + '. Найдено записей: ' + seen.size + '.' + errors;
  }
  async function worker() {
   while (names.length && !controller.signal.aborted) {
    const name = names.shift();
    const timeout = new AbortController();
    const abort = () => timeout.abort();
    controller.signal.addEventListener('abort', abort);
    const timer = setTimeout(abort, 150000);
    try {
     const result = await lookup(name, term, timeout.signal, message => {
      if (total === 1 && pending === controller) status.textContent = message;
     });
     if (pending !== controller) return;
     if (!result) throw new Error('Время ожидания истекло.');
     const users = result.users;
     for (const user of users) {
      if (seen.has(user.username)) continue;
      seen.add(user.username);
      renderUser(user);
     }
     if (total === 1) {
      status.textContent = !users.length
       ? 'Совпадений нет. ' + (result.checked ? result.checked + ' ' : '') + (allDomainsAvailable() ? 'Попробуйте поиск во всех доменах.' : 'Проверьте фамилию или логин.')
       : users.some(user => user.match === 'similar')
        ? 'Похожие ФИО показаны ниже. Сверьте имя и логин перед выбором.'
        : 'Выберите сотрудника, затем назначьте роль и сохраните карточку.';
     }
    } catch (error) {
     if (pending !== controller) return;
     failed.push(name);
     if (total === 1) status.textContent = timeout.signal.aborted ? 'AD не ответила вовремя.' : error.message;
    } finally {
     clearTimeout(timer);
     controller.signal.removeEventListener('abort', abort);
    }
    checked++;
    if (total > 1) progress();
   }
  }
  status.textContent = 'Поиск в домене…';
  // The portal has two background catalog workers. Show matches as they arrive.
  await Promise.all([worker(), worker()]);
  if (pending === controller) cancel();
 }
 button.addEventListener('click', () => search(false));
 all.addEventListener('click', () => search(true));
 function renderUser(user) {

    const item = document.createElement('button'); item.type = 'button'; item.className = 'user-ad-result'; item.textContent = user.full_name || user.username;
    const login = document.createElement('small'); login.textContent = user.username; item.append(login);
    if (user.portal_id) {
     const hint = document.createElement('small');
     hint.textContent = 'Уже на портале · Открыть карточку →';
     item.append(hint);
     item.addEventListener('click', () => {
      cancel();
      const url = new URL(location.href);
      url.searchParams.set('edit', user.portal_id);
      url.searchParams.delete('person');
      url.hash = 'user-editor';
      location.assign(url);
     });
     results.append(item);
     return;
    }
    if (user.match) {
     const hint = document.createElement('small');
     hint.textContent = user.match === 'latin' ? 'Совпадение по латинице' : 'Похожее ФИО';
     item.append(hint);
    }
    item.addEventListener('click', () => {
     if (pending) cancel();
     const loginField = document.getElementById('id_username');
     if (loginField.value && loginField.value.toLowerCase() !== user.username.toLowerCase()) document.getElementById('id_report_author').value = '';
     if (loginField.value.toLowerCase() !== user.username.toLowerCase()) {
      email.value = '';
      importedEmail = '';
     }
     loginField.value = user.username;
     updateMailButton();
     loadEmail();
     const parts = (user.full_name || '').trim().split(/\s+/);
     document.getElementById('id_last_name').value = parts.shift() || '';
     document.getElementById('id_first_name').value = parts.join(' ');
     document.getElementById('id_last_name').dispatchEvent(new Event('input', {bubbles: true}));
     document.getElementById('id_password1').value = ''; document.getElementById('id_password2').value = '';
     status.textContent = 'Сотрудник выбран. Назначьте роль и доступ к отчётам, затем нажмите «Добавить пользователя».';
    }); results.append(item);
 }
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
    updateButtons();
    domainStatus.textContent = `Доменов: ${data.domains.length}. Выберите домен сотрудника. Можно также указать DOMAIN\\login в поиске.`;
    break;
   }
  } catch (error) { domainStatus.textContent = 'Не удалось получить домены AD. Основной домен остаётся доступен.'; domainsLoaded = false; }
 });
 query.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); button.click(); } });
})();
