/* Integer-cent budget shared across tabs, independent for each payment. */
(() => {
 const cards=[...document.querySelectorAll('[data-pool-payment]')];if(!cards.length)return;
 const cents=value=>Math.round(Number(String(value).replace(/\s/g,'').replace(',','.'))*100);
 const money=value=>(value/100).toLocaleString('ru-RU',{minimumFractionDigits:2,maximumFractionDigits:2});
 for(const card of cards){
  const budget=cents(card.dataset.fundAmount),fixed=cents(card.dataset.fixedAllocated);
  const inputs=[...document.querySelectorAll('[data-shared-input]')].filter(i=>i.dataset.rebalancePayment===card.dataset.poolPayment);
  if(!inputs.length||!Number.isSafeInteger(budget)||!Number.isSafeInteger(fixed)||inputs.some(i=>!Number.isSafeInteger(cents(i.value))))continue;
  const members=inputs.map(input=>{
   const value=cents(input.value),minimum=cents(input.dataset.minimum),original=cents(input.dataset.original);
   const box=document.createElement('div');box.className='pd-slider';const range=document.createElement('input');
   range.type='range';range.min=String(minimum);range.max=String(Math.max(minimum,budget-fixed));range.step='1';range.value=String(Math.max(minimum,value));range.setAttribute('aria-label',input.getAttribute('aria-label'));
   const hint=document.createElement('small');input.before(box);box.append(input,range,hint);input.type='text';input.dataset.amountEditor='true';
   return {input,range,hint,value,minimum,original};
  });
  const remaining=()=>budget-fixed-members.reduce((sum,m)=>sum+m.value,0);
  const refresh=()=>{const rest=remaining();card.querySelector('[data-allocated]').textContent=money(budget-rest);card.querySelector('[data-remaining]').textContent=money(rest);card.dataset.unallocated=String(rest!==0);
   const office = card.querySelector('[data-office-allocated]');
   const recipients = members.filter(m => m.input.dataset.rebalanceKind === 'Бэк-офис');
   if (office && recipients.length) office.textContent = money(recipients.reduce((sum,m) => sum + m.value, 0));
   document.querySelectorAll('[data-kind-fund]').forEach(kindCard=>{
    if(kindCard.dataset.fundPayment!==card.dataset.poolPayment)return;
    const ownBudget=cents(kindCard.dataset.fundAmount),ownFixed=cents(kindCard.dataset.fixedAllocated);
    const assigned=ownFixed+members.filter(m=>m.input.dataset.rebalanceKind===kindCard.dataset.fundKind).reduce((sum,m)=>sum+m.value,0);
    if(!Number.isSafeInteger(ownBudget)||!Number.isSafeInteger(assigned))return;
    kindCard.querySelector('[data-kind-allocated]').textContent=money(assigned);
    kindCard.querySelector('[data-kind-remaining]').textContent=money(ownBudget-assigned);
   });
   for(const m of members){m.range.value=String(Math.max(m.minimum,m.value));m.range.setAttribute('aria-valuetext',money(m.value));m.input.setCustomValidity(m.value<m.minimum?'Ниже допустимого минимума.':rest<0?'Превышен общий остаток выплаты.':'');const reduction=m.original>0?(1-m.value/m.original)*100:0;const label=m.input.closest('tr')?.querySelector('[data-reduction-label]');if(label)label.textContent=m.original>0?'Уменьшение: '+reduction.toLocaleString('ru-RU',{maximumFractionDigits:2})+'%':'';m.hint.textContent=`Минимум ${money(m.minimum)} · уменьшение ${reduction.toLocaleString('ru-RU',{maximumFractionDigits:2})}% · доступно добавить ${money(Math.max(0,rest))}`;}
  };
  const equalButton = [...document.querySelectorAll('[data-equal-sales]')]
    .find(button => button.dataset.equalSales === card.dataset.poolPayment);
  if (equalButton) {
    const status = equalButton.nextElementSibling;
    const sales = members.filter(m => m.input.dataset.rebalanceKind === 'Продажи');
    const fund = [...document.querySelectorAll('[data-kind-fund]')].find(el =>
      el.dataset.fundKind === 'Продажи' && el.dataset.fundPayment === card.dataset.poolPayment);
    if (sales.length && fund) {
      // Fixed allocations include other tabs and immutable negative corrections.
      const own = cents(fund.dataset.fundAmount) - cents(fund.dataset.fixedAllocated);
      const available = Math.min(own, budget - fixed);
      if (Number.isSafeInteger(available) && available > 0) {
        equalButton.disabled = false;
        const summary = 'К распределению ' + money(available) + ' · сотрудников ' + sales.length;
        status.textContent = summary;
        equalButton.addEventListener('click', () => {
          const share = Math.floor(available / sales.length);
          const remainder = available % sales.length;
          sales.forEach((member, index) => {
            member.value = share + (index < remainder ? 1 : 0);
            member.input.value = (member.value / 100).toFixed(2);
          });
          refresh();
          status.textContent = 'Распределено ' + money(available) + '. Проверьте суммы и сохраните распределение.';
        });
        sales.forEach(m => {
          for (const control of [m.input, m.range]) {
            control.addEventListener('input', () => { status.textContent = summary; });
          }
        });
      } else {
        status.textContent = 'Нет доступной суммы для распределения';
      }
    }
  }
  const signed=value=>/^[+-]/.test(value.replace(/\s/g,''));
  const commitRelative=m=>{
   const text=m.input.value.replace(/\s/g,'');
   if(!signed(text))return true;
   if(!/^[+-]\d+(?:[.,]\d{1,2})?$/.test(text)){m.input.setCustomValidity('Введите изменение, например +3 или -3,50.');return false;}
   const delta=cents(text),value=m.value+delta;
   if(!Number.isSafeInteger(delta)||!Number.isSafeInteger(value)){m.input.setCustomValidity('Сумма слишком велика.');return false;}
   if(value<m.minimum){m.input.setCustomValidity('Изменение уменьшает премию ниже допустимого минимума.');return false;}
   if(delta>Math.max(0,remaining())){m.input.setCustomValidity('Недостаточно общего остатка для увеличения премии.');return false;}
   m.value=value;m.input.value=(value/100).toFixed(2);refresh();return true;
  };
  for(const m of members){m.range.addEventListener('input',()=>{const ceiling=m.value+Math.max(0,remaining());m.value=Math.max(m.minimum,Math.min(Number(m.range.value),ceiling));m.input.value=(m.value/100).toFixed(2);refresh();});
   m.input.addEventListener('input',()=>{
    const text=m.input.value.replace(/\s/g,'');
    if(signed(text)){m.input.setCustomValidity(/^[+-]\d+(?:[.,]\d{1,2})?$/.test(text)?'':'Введите изменение, например +3 или -3,50.');return;}
    const value=cents(text);if(!/^\d+(?:[.,]\d{1,2})?$/.test(text)||!Number.isSafeInteger(value)){m.input.setCustomValidity('Введите сумму с точностью до копеек.');return;}m.value=value;refresh();
   });
   m.input.addEventListener('change',()=>commitRelative(m));
   m.input.addEventListener('blur',()=>commitRelative(m));
   m.input.addEventListener('keydown',event=>{if(event.key==='Enter'&&signed(m.input.value)){event.preventDefault();if(!commitRelative(m))m.input.reportValidity();}});
  }
  inputs[0].form?.addEventListener('submit',event=>{const valid=members.map(commitRelative).every(Boolean);if(!valid){event.preventDefault();members.find(m=>!m.input.validity.valid)?.input.reportValidity();}},true);
  refresh();
 }
})();
