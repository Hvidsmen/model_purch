(() => {
  const form = document.getElementById('report-check');
  if (!form) return;
  const start = form.querySelector('button');
  const save = document.getElementById('report-download');
  const status = document.getElementById('report-progress');
  const result = document.getElementById('report-result');
  const add = (parent, tag, text = '') => {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  };
  function table(titles) {
    const grid = add(result, 'table');
    const header = add(add(grid, 'thead'), 'tr');
    titles.forEach(t => add(header, 'th', t));
    const body = add(grid, 'tbody');
    return items => {
      const row = add(body, 'tr');
      items.forEach(item => add(row, 'td', item));
      return row;
    };
  }
  async function check(step) {
    const body = new FormData(form);
    body.set('step', step);
    const response = await fetch(form.action, {method: 'POST', body, mode: 'same-origin', cache: 'no-store'});
    if (response.redirected) throw new Error('Войдите на портал заново.');
    const data = await response.json().catch(() => ({error: 'HTTP '+response.status}));
    if (!response.ok || data.error) throw new Error(data.error || 'HTTP '+response.status);
    return data;
  }
  save.onclick = () => {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob(['\ufeff', status.innerText, '\n', result.innerText], {type:'text/plain;charset=utf-8'}));
    link.download = 'report-check-2026.txt';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 2000);
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (start.disabled) return;
    start.disabled = true;
    save.hidden = true;
    result.replaceChildren();
    status.textContent = 'Проверяем заполнение таблиц…';
    try {
      const info = await check('inventory');
      const sql = info.database === 'microsoft';
      const yes = flag => flag ? 'да' : 'нет';
      add(result,'p', (sql ? 'Microsoft SQL Server' : info.database)+' · '+info.date+' · '+info.scenario+' · '+info.run);
      add(result,'p','Индексированные таблицы — '+yes(info.indexed)+'. Числовые поля включены — '+yes(info.metrics)+'. Версия коэффициентов актуальна — '+yes(info.coefficients)+'.');
      add(result,'p',info.periods ? 'Итоги по сотрудникам и периодам подготовлены и сверены при публикации. В сводных отчётах они читаются из Period.' : 'Готовых итогов Period у этого расчёта нет.');
      const rows = table(['Отчёт','Получены данные из таблиц','SQL SUM','Запрос к архиву','Время, мс']);
      const used = new Set(), summed = new Set();
      let errors = 0, archive = false;
      for (const [step,label] of Object.entries(info.steps)) {
        status.textContent = 'Проверяем «'+label+'»…';
        try {
          const data = await check(step);
          data.used.forEach(key => used.add(key));
          data.summed.forEach(key => summed.add(key));
          archive ||= data.archive;
          rows([label,data.used.join(', ') || 'Нет подтверждения',data.summed.join(', ') || '—',yes(data.archive),data.ms]);
        } catch (error) {
          errors++;
          rows([label,error.message,'—','—','—']).className = 'unconfirmed';
        }
      }
      const totals = table(['Таблица','Строк в расчёте','С числовыми полями','Чтение подтверждено']);
      for (const [name,counts] of Object.entries(info.tables)) {
        totals([name,counts.rows,counts.prepared ?? '—',yes(used.has(name))]).className = used.has(name) ? 'confirmed' : 'unconfirmed';
      }
      const missing = Object.keys(info.tables).filter(k => !used.has(k));
      const noSum = Object.keys(info.tables).filter(k => info.tables[k].prepared !== undefined && !(info.periods && k === 'Premium' && used.has('Period')) && !summed.has(k));
      const notes = [];
      if (!sql) notes.push('Подключение к MSSQL не подтверждено.');
      if (missing.length) notes.push('Чтение не подтверждено для '+missing.join(', ')+'.');
      if (noSum.length) notes.push('SQL SUM не подтверждён для '+noSum.join(', ')+'.');
      const incomplete = Object.keys(info.tables).filter(k => info.tables[k].prepared !== undefined && info.tables[k].prepared < info.tables[k].rows);
      if (incomplete.length) notes.push('Числовые поля заполнены не у всех строк в '+incomplete.join(', ')+'.');
      if (archive) notes.push('Есть обращения к архиву.');
      if (errors) notes.push('Незавершённых проверок — '+errors+'.');
      status.textContent = 'Проверено таблиц с подтверждённым чтением — '+used.size+' из '+Object.keys(info.tables).length+'. '+notes.join(' ');
      status.className = notes.length ? 'unconfirmed' : 'confirmed';
      add(result,'p','Результат относится к проверенным выборкам. Пустая выборка или ответ из кеша не подтверждают чтение таблицы. Время включает формирование страницы.');
      save.hidden = false;
    } catch (error) {
      status.textContent = 'Проверка не завершена. '+error.message;
    } finally {
      start.disabled = false;
    }
  };
})();
