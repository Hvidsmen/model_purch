(() => {
 let panel=null, controller=null, timer=null;
 const details=document.getElementById('deal-detail-toggle'),storageKey='deal-columns:'+location.pathname;
 if(details){try{if(sessionStorage.getItem(storageKey)==='1'){details.checked=true;document.querySelectorAll('[data-deal-detail]').forEach(cell=>cell.hidden=false);}}catch(_){}details.addEventListener('change',()=>{try{sessionStorage.setItem(storageKey,details.checked?'1':'0');}catch(_){}});}
 function close(){clearTimeout(timer);controller?.abort();panel?.remove();panel=null;}
 function target(){const url=new URL(location.href);['_column_choices','_partner_column_choices','_column_search','export','page','_partner','_partner_rows'].forEach(k=>url.searchParams.delete(k));url.searchParams.set('run','1');return url;}
 document.addEventListener('click',event=>{
  const button=event.target.closest('[data-deal-column]');
  if(!button){if(panel&&!panel.contains(event.target))close();return;}
  close();const index=button.dataset.dealColumn,prefix=button.dataset.columnGroup==='partner'?'partner_col_':'col_',choiceEndpoint=prefix==='partner_col_'?'_partner_column_choices':'_column_choices',key=prefix+index,url=target();
  const selected=new Map(url.searchParams.getAll(key).map(v=>[v,v||'—']));let constrained=url.searchParams.has(key);
  panel=document.createElement('section');const menu=panel;menu.className='deal-column-menu';menu.setAttribute('role','dialog');menu.setAttribute('aria-label',button.textContent.trim());
  const heading=document.createElement('strong');heading.textContent=button.textContent.trim();menu.append(heading);
  function action(text,fn){const b=document.createElement('button');b.type='button';b.textContent=text;b.addEventListener('click',fn);menu.append(b);return b;}
  action('По возрастанию ↑',()=>sort('asc'));action('По убыванию ↓',()=>sort('desc'));action('Сбросить сортировку',()=>{url.searchParams.delete(prefix+'sort');url.searchParams.delete(prefix+'dir');location.assign(url);});
  function sort(direction){url.searchParams.set(prefix+'sort',index);url.searchParams.set(prefix+'dir',direction);location.assign(url);}
  const search=document.createElement('input');search.type='search';search.placeholder='Поиск значений';search.setAttribute('aria-label','Поиск значений');menu.append(search);
  const status=document.createElement('p');status.setAttribute('role','status');menu.append(status);
  const list=document.createElement('div');list.className='deal-column-options';menu.append(list);
  action('Выбрать найденные',()=>{constrained=true;list.querySelectorAll('input').forEach(input=>{input.checked=true;selected.set(input.value,input.dataset.label);});});
  action('Снять выбор',()=>{constrained=true;selected.clear();list.querySelectorAll('input').forEach(input=>input.checked=false);});
  action('Все значения — сбросить фильтр',()=>{url.searchParams.delete(key);location.assign(url);});
  const apply=action('Применить фильтр',()=>{
   if(constrained&&!selected.size){status.textContent='Выберите хотя бы одно значение или сбросьте фильтр.';return;}
   url.searchParams.delete(key);if(constrained)for(const value of selected.keys())url.searchParams.append(key,value);location.assign(url);
  });
  action('Закрыть',()=>{close();button.focus();});
  async function load(){controller?.abort();const request=new AbortController();controller=request;status.textContent='Загружаем значения…';apply.disabled=true;
   const endpoint=target();endpoint.searchParams.set(choiceEndpoint,index);endpoint.searchParams.set('_column_search',search.value);
   try{const response=await fetch(endpoint,{signal:request.signal,credentials:'same-origin',headers:{Accept:'application/json'}});const data=await response.json();if(!response.ok)throw Error(data.errors?.join(' ')||'Не удалось загрузить значения.');if(panel!==menu)return;
    list.replaceChildren();const options=new Map(data.options.map(o=>[o.value,o.label]));for(const [v,l] of selected)if(!options.has(v))options.set(v,l);
    for(const [v,text] of options){const label=document.createElement('label'),input=document.createElement('input');input.type='checkbox';input.value=v;input.dataset.label=text;input.checked=constrained&&selected.has(v);
     input.addEventListener('change',()=>{if(!constrained){selected.clear();list.querySelectorAll('input:checked').forEach(i=>selected.set(i.value,i.dataset.label));constrained=true;}else if(input.checked)selected.set(v,text);else selected.delete(v);});label.append(input,document.createTextNode(text));list.append(label);}
    status.textContent=(data.more?'Первые 100 значений. Уточните поиск.':'Значений: '+data.options.length);apply.disabled=false;
   }catch(error){if(error.name!=='AbortError'&&panel===menu){status.textContent='Не удалось загрузить значения. Повторите поиск.';apply.disabled=true;}}
  }
  search.addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(load,250);});menu.addEventListener('keydown',e=>{if(e.key==='Escape'){close();button.focus();}if(e.key==='Enter'&&e.target===search){e.preventDefault();clearTimeout(timer);load();}});
  document.body.append(menu);const rect=button.getBoundingClientRect();menu.style.left=Math.max(8,Math.min(rect.left,innerWidth-338))+'px';const top=Math.max(8,Math.min(rect.bottom+4,innerHeight-560));menu.style.top=top+'px';menu.style.maxHeight=(innerHeight-top-8)+'px';search.focus();load();
 });
 window.addEventListener('resize',close);window.addEventListener('scroll',event=>{if(panel&&!panel.contains(event.target))close();},true);
})();
