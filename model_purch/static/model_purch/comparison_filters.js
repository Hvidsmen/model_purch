document.querySelectorAll('select[data-comparison-filter]').forEach(select => {
    const multi=select.multiple;
    const trigger=document.createElement('button');
    trigger.type='button';trigger.className='cf-trigger';
    trigger.setAttribute('aria-label',select.getAttribute('aria-label') || 'Фильтр');
    trigger.setAttribute('aria-expanded','false');
    const popup=document.createElement('div');popup.className='cf-popup';popup.hidden=true;
    const search=document.createElement('input');search.type='search';search.placeholder='Поиск…';
    search.setAttribute('aria-label','Поиск: '+trigger.getAttribute('aria-label'));
    const actions=document.createElement('div');actions.className='cf-actions';
    const all=document.createElement('button');all.type='button';all.textContent='Выбрать всё';
    const clear=document.createElement('button');clear.type='button';clear.textContent='Снять всё';
    actions.append(all,clear);
    const list=document.createElement('div');list.className='cf-options';
    const done=document.createElement('button');done.type='button';done.className='cf-done';done.textContent='Готово';
    popup.append(search);if(multi)popup.append(actions);popup.append(list,done);
    select.after(trigger);select.hidden=true;document.body.append(popup);
    function sync(){
        const selected=Array.from(select.selectedOptions);
        trigger.textContent=!selected.length?'Все':selected.length===1?selected[0].textContent:`Выбрано: ${selected.length}`;
        trigger.title=selected.map(o=>o.textContent).join(', ') || 'Все значения';
        trigger.classList.toggle('is-selected',multi && selected.length>0);
    }
    function close(){popup.hidden=true;trigger.setAttribute('aria-expanded','false');}
    function filtered(){const q=search.value.trim().toLocaleLowerCase('ru');return Array.from(select.options).filter(o=>o.textContent.toLocaleLowerCase('ru').includes(q));}
    function render(){
        list.replaceChildren();
        for(const option of filtered()){
            const label=document.createElement('label');
            const input=document.createElement('input');input.type=multi?'checkbox':'radio';
            input.checked=option.selected;input.disabled=option.disabled;
            input.addEventListener('change',()=>{
                if(multi)option.selected=input.checked;else select.value=option.value;
                select.dispatchEvent(new Event('change',{bubbles:true}));sync();
                if(!multi){close();trigger.focus();}
            });
            label.append(input,document.createTextNode(option.textContent));list.append(label);
        }
        if(!list.children.length){const empty=document.createElement('p');empty.textContent='Нет совпадений';list.append(empty);}
        all.textContent=search.value?'Выбрать найденные':'Выбрать всё';
    }
    function fit(){if(popup.hidden)return;const r=trigger.getBoundingClientRect();
        popup.style.width=Math.min(340,innerWidth-24)+'px';
        popup.style.left=Math.max(12,Math.min(r.left,innerWidth-popup.offsetWidth-12))+'px';
        const below=innerHeight-r.bottom-12,above=r.top-12,up=below<240&&above>below;
        popup.style.top=up?'auto':r.bottom+5+'px';popup.style.bottom=up?innerHeight-r.top+5+'px':'auto';
        list.style.maxHeight=Math.max(60,Math.min(250,(up?above:below)-145))+'px';
    }
    trigger.addEventListener('click',()=>{const open=popup.hidden;document.dispatchEvent(new Event('comparison-close-filters'));
        if(open){popup.hidden=false;trigger.setAttribute('aria-expanded','true');search.value='';render();fit();search.focus();}
    });
    all.addEventListener('click',()=>{filtered().filter(o=>!o.disabled).forEach(o=>o.selected=true);sync();render();});
    clear.addEventListener('click',()=>{Array.from(select.options).forEach(o=>o.selected=false);sync();render();});
    done.addEventListener('click',()=>{close();trigger.focus();});
    search.addEventListener('input',()=>{render();fit();});
    popup.addEventListener('keydown',event=>{if(event.key==='Escape'){close();trigger.focus();}if(event.key==='Enter'&&event.target===search){event.preventDefault();list.querySelector('input')?.focus();}});
    document.addEventListener('comparison-close-filters',close);
    document.addEventListener('click',event=>{if(!popup.contains(event.target)&&!trigger.contains(event.target))close();});
    window.addEventListener('resize',fit);window.addEventListener('scroll',fit,true);
    select.addEventListener('change',sync);sync();
});
