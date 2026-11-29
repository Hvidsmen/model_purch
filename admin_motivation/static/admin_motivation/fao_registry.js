(() => {
  const picker = document.querySelector('[data-fao-picker]');
  if (picker) {
    const input = picker.querySelector('[data-fao-search]');
    const choice = picker.querySelector('[data-fao-choice]');
    const add = picker.querySelector('[data-fao-add]');
    const status = picker.querySelector('[data-fao-picker-status]');
    const list = picker.querySelector('[role=listbox]');
    let timer, controller;
    const close = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); };
    const search = async () => {
      controller?.abort(); controller = new AbortController();
      const request = controller;
      const url = new URL(picker.dataset.url, location.href);
      url.searchParams.set('action', 'documents'); url.searchParams.set('q', input.value.trim());
      status.textContent = 'Поиск документов…';
      try {
        const response = await fetch(url, {signal: request.signal, headers: {Accept: 'application/json'}});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Поиск недоступен.');
        if (controller !== request) return;
        list.replaceChildren();
        const head = document.createElement('div'); head.className = 'fao-option-head';
        for (const title of ['Номер документа', 'Дата документа', 'Дата ОЗС']) { const span = document.createElement('span'); span.textContent = title; head.append(span); }
        list.append(head);
        for (const row of data.results) {
          const button = document.createElement('button'); button.type = 'button'; button.className = 'fao-option'; button.setAttribute('role', 'option');
          for (const value of [row.number, row.document_date, row.ozs_date]) { const span = document.createElement('span'); span.textContent = value; button.append(span); }
          const branch = document.createElement('small'); branch.textContent = row.branch; button.firstChild.append(branch);
          button.addEventListener('click', () => { input.value = row.number; choice.value = row.token; add.disabled = false; status.textContent = `${row.document_date} · ОЗС ${row.ozs_date} · ${row.branch}`; close(); });
          list.append(button);
        }
        list.hidden = !data.results.length; input.setAttribute('aria-expanded', String(!list.hidden));
        status.textContent = data.results.length ? (data.more ? 'Показаны первые 50 документов. Уточните номер.' : 'Выберите документ из списка.') : 'Документы не найдены или период их подразделения уже закрыт ФАО.';
      } catch (error) { if (error.name !== 'AbortError' && controller === request) { close(); status.textContent = error.message; } }
    };
    input.addEventListener('input', () => { choice.value = ''; add.disabled = true; close(); controller?.abort(); clearTimeout(timer); timer = setTimeout(search, 300); });
    input.addEventListener('focus', () => { if (!choice.value) { clearTimeout(timer); search(); } });
    picker.addEventListener('keydown', event => {
      if (event.key === 'Escape') close();
      if (event.key === 'ArrowDown' && event.target === input) { event.preventDefault(); list.querySelector('button')?.focus(); }
      if (event.target.matches('.fao-option') && ['ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); const next = event.key === 'ArrowDown' ? event.target.nextElementSibling : event.target.previousElementSibling; if (next?.matches('button')) next.focus(); else input.focus(); }
      if (event.key === 'Enter' && event.target === input && !choice.value) { event.preventDefault(); search(); }
    });
    document.addEventListener('click', event => { if (!picker.contains(event.target)) close(); });
  }
  const dialog = document.querySelector('[data-fao-dialog]');
  if (dialog) { dialog.showModal(); dialog.addEventListener('cancel', event => { event.preventDefault(); location.href = dialog.querySelector('[aria-label="Закрыть окно документа"]').href; }); }
})();
