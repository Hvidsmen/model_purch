(() => {
  'use strict';
  const root = document.querySelector('.ir-page');
  if (!root) return;
  root.querySelectorAll('[data-confirm-delete]').forEach(form => form.addEventListener('submit', event => {
    if (!window.confirm('Удалить это индивидуальное правило из черновика?')) event.preventDefault();
  }));
  const form = root.querySelector('#individual-rule-form');
  if (!form) return;
  const catalog = JSON.parse(document.getElementById('individual-recipient-catalog').textContent);
  const kind = form.querySelector('[name=kind]');
  const author = form.querySelector('[name=author]');
  const branch = form.querySelector('[name=subdivision]');
  const help = root.querySelector('#individual-branch-help');
  const branchValue = form.querySelector('#individual-branch-value');
  const options = (select, values, placeholder, selected) => {
    select.replaceChildren(new Option(placeholder, ''), ...values.map(value => new Option(value, value)));
    select.value = values.includes(selected) ? selected : '';
  };
  function syncBranches() {
    const person = (catalog[kind.value] || []).find(row => row.name === author.value);
    const branches = person ? person.branches : [];
    const selected = branch.value;
    options(branch, branches, author.value ? 'Выберите подразделение' : 'Сначала выберите сотрудника', selected);
    branch.disabled = branches.length <= 1;
    if (branches.length === 1) {
      branch.value = branches[0];
      help.textContent = 'Подставлено из привязок сотрудника.';
    } else {
      help.textContent = branches.length ? 'Выберите из закреплённых подразделений.' : author.value ? 'Нет назначенных подразделений. Добавьте привязку в справочнике.' : 'Подразделение появится после выбора сотрудника.';
    }
    branchValue.disabled = !branch.disabled;
    branchValue.value = branch.value;
  }
  function syncAuthors() {
    const selected = author.value;
    options(author, (catalog[kind.value] || []).map(row => row.name), 'Выберите сотрудника', selected);
    syncBranches();
  }
  kind.addEventListener('change', syncAuthors);
  author.addEventListener('change', syncBranches);
  syncAuthors();
  root.querySelectorAll('[data-selection]').forEach(group => {
    const choices = [...group.querySelectorAll('[data-choice]')];
    const count = group.querySelector('[data-choice-count]');
    const search = group.querySelector('[data-choice-search]');
    const empty = group.querySelector('.ir-search-empty');
    const extra = group.querySelector('[name=extra_channels]');
    const normalize = value => value.normalize('NFKC').toLocaleLowerCase('ru').replace(/ё/g, 'е').trim();
    function refresh() {
      const values = new Set(choices.filter(label => label.querySelector('input').checked).map(label => normalize(label.querySelector('input').value)));
      if (extra) extra.value.split(/[,;\r\n]+/).map(normalize).filter(Boolean).forEach(value => values.add(value));
      const selected = values.size;
      count.textContent = selected ? `Выбрано: ${selected}` : count.dataset.empty;
      let visible = 0;
      choices.forEach(label => {
        label.hidden = !!search && !normalize(label.textContent).includes(normalize(search.value));
        if (!label.hidden) visible++;
      });
      if (empty) empty.hidden = visible !== 0;
    }
    group.addEventListener('change', refresh);
    if (search) search.addEventListener('input', refresh);
    if (extra) extra.addEventListener('input', refresh);
    group.querySelector('[data-choice-reset]').addEventListener('click', () => {
      choices.forEach(label => { label.querySelector('input').checked = false; });
      if (extra) extra.value = '';
      refresh();
    });
    refresh();
  });
})();
