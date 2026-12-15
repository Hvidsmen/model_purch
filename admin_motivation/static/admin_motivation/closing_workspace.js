(() => {
 const root=document.querySelector('[data-closing-comparisons]');if(!root)return;
 const dialog=document.getElementById('closing-detail-dialog'),frame=dialog.querySelector('iframe');
 const money=value=>value==null?'—':Number(value).toLocaleString('ru-RU',{minimumFractionDigits:2,maximumFractionDigits:2});
 const coefficient=value=>value==null?'—':Number(value).toLocaleString('ru-RU',{maximumFractionDigits:4});

 const status=document.querySelector('[data-closing-status]');
 let controller;
 async function refresh(){controller?.abort();controller=new AbortController();const url=new URL(root.dataset.closingComparisons,location.href);url.searchParams.set('year',root.dataset.year);url.searchParams.set('period',root.dataset.period);url.searchParams.set('dual','1');status.textContent='Загружаем суммы к выплате…';
  try{const response=await fetch(url,{signal:controller.signal,credentials:'same-origin'});const data=await response.json();if(!response.ok)throw Error(data.error||'Не удалось загрузить суммы.');if(root.dataset.displayedRun && data.execution!==root.dataset.displayedRun){
    document.querySelectorAll('input[name="displayed_run"]').forEach(input=>input.form.querySelector('button').disabled=true);
    throw Error('Расчёт изменился. Обновите страницу, чтобы проверить новые суммы.');
  }
  document.querySelectorAll('[data-impact-branch]').forEach(row=>{const values=data.rows[row.dataset.impactBranch];if(!values)return;row.querySelectorAll('[data-impact-value]').forEach(el=>{const key=el.dataset.impactValue;el.textContent=key==='coefficient'?coefficient(values[key]):(key==='percent'||key.endsWith('_fact_percent'))?(values[key]==null?'—':money(values[key])+'%'):money(values[key]);});row.querySelectorAll('[data-fund-value]').forEach(el=>{el.textContent=money(values[el.dataset.fundValue]);});});status.textContent='Суммы за выбранный период · USD и RUB · до распределения директором. '+(data.plan_fact_error||'План, факт и доли от факта — по суммам в USD.');}
  catch(error){if(error.name!=='AbortError')status.textContent=error.message;}
 }
 document.querySelectorAll('[data-closing-details]').forEach(link=>link.addEventListener('click',event=>{event.preventDefault();const url=new URL(link.href);url.searchParams.set('currency','USD');frame.src=url;dialog.dataset.branch=link.dataset.closingDetails;dialog.showModal();}));
 dialog.addEventListener('click',event=>{if(event.target===dialog)dialog.close();});
 dialog.addEventListener('close',()=>{frame.src='about:blank';});
 window.addEventListener('message',event=>{if(event.origin!==location.origin||event.source!==frame.contentWindow)return;if(event.data?.closingClose)dialog.close();if(event.data?.closingSaved){const pending={};document.querySelectorAll('.pw-grid input[data-branch-multiplier]').forEach(input=>{if(input.value!==input.dataset.initialValue&&input.name!=='coefficient_'+dialog.dataset.branch)pending[input.name]=input.value;});sessionStorage.setItem('closing-unsaved:'+location.pathname+location.search,JSON.stringify(pending));location.reload();}});
 try{const key='closing-unsaved:'+location.pathname+location.search;const pending=JSON.parse(sessionStorage.getItem(key)||'{}');sessionStorage.removeItem(key);Object.entries(pending).forEach(([name,value])=>{const input=document.getElementsByName(name)[0];if(input?.matches('input[data-branch-multiplier]')&&!input.disabled){input.value=value;input.dispatchEvent(new Event('input',{bubbles:true}));}});}catch{}
 document.querySelectorAll('[data-confirm-coefficient]').forEach(form=>{
  const button=form.querySelector('button'),input=document.getElementsByName('coefficient_'+form.dataset.confirmCoefficient)[0],rowStatus=form.querySelector('[data-row-confirm-status]');if(!input||input.disabled)return;button.disabled=false;
  form.addEventListener('submit',async event=>{event.preventDefault();button.disabled=true;rowStatus.textContent='Подтверждаем…';
   const data=new FormData(form);data.set('coefficient',input.value);
   try{const response=await fetch(location.href,{method:'POST',body:data,credentials:'same-origin'});if(!response.headers.get('content-type')?.includes('application/json'))throw Error('Не удалось подтвердить. Обновите страницу и повторите.');const result=await response.json();if(!response.ok)throw Error(result.error||'Проверьте множитель.');
    const pending={};document.querySelectorAll('.pw-grid input[data-branch-multiplier]').forEach(other=>{if(other!==input&&!other.disabled&&other.value!==other.dataset.initialValue)pending[other.name]=other.value;});
    sessionStorage.setItem('closing-unsaved:'+location.pathname+location.search,JSON.stringify(pending));location.reload();
   }catch(error){rowStatus.textContent=error.message;button.disabled=false;}
  });
 });
 document.querySelector('[data-closing-refresh]')?.addEventListener('click',refresh);refresh();
})();
