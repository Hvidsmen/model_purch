/* Keep Django's selected options as the submitted source of assignments. */
document.querySelectorAll('[data-curator-assignments]').forEach(container => {
    const source = container.querySelector('select[multiple]');
    if (!source) return;
    const picker = document.createElement('div');
    picker.className = 'cu-assignment-picker';
    const search = document.createElement('input');
    search.type = 'search';
    search.placeholder = 'Поиск подразделения';
    search.setAttribute('aria-label', 'Поиск подразделения');
    search.style.width = '100%';
    search.style.flexBasis = '100%';
    const select = document.createElement('select');
    select.id = source.id + '-add';
    select.setAttribute('aria-label', 'Подразделение для добавления');
    const add = document.createElement('button');
    add.type = 'button';
    add.textContent = 'Добавить';
    picker.append(search, select, add);
    const list = document.createElement('ul');
    list.className = 'cu-assignment-list';
    list.setAttribute('aria-live', 'polite');
    const note = document.createElement('small');
    note.className = 'helptext';
    note.textContent = 'Добавьте или уберите подразделения, затем нажмите «Сохранить куратора и назначения».';
    const render = () => {
        const previous = select.value;
        const query = search.value.trim().toLocaleLowerCase('ru');
        select.replaceChildren(new Option('Выберите подразделение', ''));
        list.replaceChildren();
        Array.from(source.options).forEach(option => {
            if (!option.selected) {
                if (option.textContent.toLocaleLowerCase('ru').includes(query)) {
                    select.add(new Option(option.textContent, option.value));
                }
                return;
            }
            const row = document.createElement('li');
            const label = document.createElement('span');
            label.textContent = option.textContent;
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.textContent = 'Убрать';
            remove.setAttribute('aria-label', 'Убрать ' + option.textContent);
            remove.addEventListener('click', () => {
                option.selected = false;
                source.dispatchEvent(new Event('change', {bubbles: true}));
                render();
                select.focus();
            });
            row.append(label, remove);
            list.append(row);
        });
        if (!list.children.length) {
            const empty = document.createElement('li');
            empty.textContent = 'Подразделения не назначены';
            list.append(empty);
        }
        if (select.options.length === 1 && query) select.options[0].textContent = 'Ничего не найдено';
        select.value = Array.from(select.options).some(o => o.value === previous) ? previous : '';
        add.disabled = !select.value;
    };
    search.addEventListener('input', render);
    search.addEventListener('keydown', event => {
        if (event.key === 'Enter') { event.preventDefault(); select.focus(); }
    });
    select.addEventListener('change', () => { add.disabled = !select.value; });
    add.addEventListener('click', () => {
        const option = Array.from(source.options).find(o => o.value === select.value);
        if (!option) return;
        option.selected = true;
        search.value = '';
        source.dispatchEvent(new Event('change', {bubbles: true}));
        render();
        select.focus();
    });
    render();
    container.append(picker, list, note);
    source.hidden = true;
    container.querySelector('label').htmlFor = select.id;
});
