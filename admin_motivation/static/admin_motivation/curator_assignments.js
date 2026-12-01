/* Keep Django's selected options as the submitted source of assignments. */
document.querySelectorAll('[data-curator-assignments]').forEach(container => {
    const source = container.querySelector('select[multiple]');
    if (!source) return;
    const exceptions = container.querySelector('select[name=included_excluded_2027]');
    const picker = document.createElement('div');
    picker.className = 'cu-assignment-picker';
    const select = document.createElement('select');
    select.id = source.id + '-add';
    select.setAttribute('data-searchable-select', '');
    select.setAttribute('aria-label', 'Подразделение для добавления');
    const add = document.createElement('button');
    add.type = 'button';
    add.textContent = 'Добавить';
    picker.append(select, add);
    const list = document.createElement('ul');
    list.className = 'cu-assignment-list';
    list.setAttribute('aria-live', 'polite');
    const note = document.createElement('small');
    note.className = 'helptext';
    note.textContent = 'Добавьте или уберите подразделения, затем нажмите «Сохранить куратора и назначения».';
    const render = () => {
        const previous = select.value;
        select.replaceChildren(new Option('Выберите подразделение', ''));
        list.replaceChildren();
        Array.from(source.options).forEach(option => {
            if (!option.selected) {
                select.add(new Option(option.textContent, option.value));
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
                const exception = exceptions && Array.from(exceptions.options).find(o => o.value === option.value);
                if (exception) exception.selected = false;
                source.dispatchEvent(new Event('change', {bubbles: true}));
                render();
                (picker.querySelector('.searchable-filter > button') || select).focus();
            });
            row.append(label);
            if (exceptions) {
                const exception = Array.from(exceptions.options).find(o => o.value === option.value);
                const toggleLabel = document.createElement('label');
                toggleLabel.style.fontWeight = 'normal';
                const toggle = document.createElement('input');
                toggle.type = 'checkbox';
                toggle.checked = Boolean(exception && exception.selected);
                toggle.addEventListener('change', () => { if (exception) exception.selected = toggle.checked; });
                toggleLabel.append(toggle, document.createTextNode('2027: учитывать, даже если подразделение исключено'));
                row.append(toggleLabel);
            }
            row.append(remove);
            list.append(row);
        });
        if (!list.children.length) {
            const empty = document.createElement('li');
            empty.textContent = 'Подразделения не назначены';
            list.append(empty);
        }
        select.value = Array.from(select.options).some(o => o.value === previous) ? previous : '';
        add.disabled = !select.value;
        select.dispatchEvent(new Event('change'));
    };
    select.addEventListener('change', () => { add.disabled = !select.value; });
    add.addEventListener('click', () => {
        const option = Array.from(source.options).find(o => o.value === select.value);
        if (!option) return;
        option.selected = true;
        source.dispatchEvent(new Event('change', {bubbles: true}));
        render();
        (picker.querySelector('.searchable-filter > button') || select).focus();
    });
    render();
    container.append(picker, list, note);
    source.hidden = true;
    container.querySelector('label').htmlFor = select.id;
});
