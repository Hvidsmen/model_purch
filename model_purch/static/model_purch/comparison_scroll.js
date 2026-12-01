/* Keep the real interactive header, including filter values and event handlers. */
(() => {
 const viewport=document.querySelector('.gc-scroll'),table=viewport?.querySelector('.gc-table');
 if(!table?.tHead)return;
 const head=table.tHead,form=table.closest('form');
 if(form&&!form.id)form.id='goods-comparison-form';
 head.querySelectorAll('select,input').forEach(el=>{if(form)el.setAttribute('form',form.id);});
 function bar(){const el=document.createElement('div');el.className='gc-top-scroll';el.tabIndex=0;el.setAttribute('aria-label','Горизонтальная прокрутка таблицы');el.append(document.createElement('div'));return el;}
 const top=bar(),fixedTop=bar();viewport.before(top);
 const floating=document.createElement('div');floating.className='gc-page gc-floating';floating.hidden=true;
 const clip=document.createElement('div');clip.className='gc-floating-clip';
 const mirror=document.createElement('table');mirror.className='gc-table';
 clip.append(mirror);floating.append(fixedTop,clip);document.body.append(floating);
 let placeholder=null,pending=false,widths=[];
 function restore(){if(placeholder){placeholder.replaceWith(head);placeholder=null;}floating.hidden=true;head.rows[head.rows.length-1].cells[0].style.transform='';}
 function measure(){
  restore();table.querySelector(':scope>colgroup[data-frozen]')?.remove();table.style.width='';table.style.tableLayout='';
  widths=Array.from(head.rows[head.rows.length-1].cells,cell=>cell.getBoundingClientRect().width);
  const group=document.createElement('colgroup');group.dataset.frozen='1';
  widths.forEach(width=>{const col=document.createElement('col');col.style.width=width+'px';group.append(col);});
  table.prepend(group);table.style.tableLayout='fixed';table.style.width=widths.reduce((a,b)=>a+b,0)+'px';
  mirror.querySelector('colgroup')?.remove();mirror.prepend(group.cloneNode(true));
  mirror.style.width=table.style.width;
  top.firstChild.style.width=table.scrollWidth+'px';fixedTop.firstChild.style.width=table.scrollWidth+'px';
  update();
 }
 function update(){
  pending=false;
  const frame=viewport.getBoundingClientRect(),rect=table.getBoundingClientRect();
  const height=head.getBoundingClientRect().height;
  const active=top.getBoundingClientRect().top<0&&rect.bottom>height+20;
  if(!active){restore();return;}
  if(!placeholder){
   placeholder=document.createElement('thead');placeholder.setAttribute('aria-hidden','true');
   const row=placeholder.insertRow(),cell=document.createElement('th');cell.colSpan=widths.length;
   cell.style.cssText=`height:${height}px;padding:0;border:0;`;
   head.replaceWith(placeholder);mirror.append(head);floating.hidden=false;
  }
  Object.assign(floating.style,{left:frame.left+'px',top:'0px',width:viewport.clientWidth+'px'});
  mirror.style.transform=`translateX(${-viewport.scrollLeft}px)`;
  const corner=head.rows[head.rows.length-1].cells[0];corner.style.transform=`translateX(${viewport.scrollLeft}px)`;
  fixedTop.scrollLeft=viewport.scrollLeft;
 }
 function schedule(){if(!pending){pending=true;requestAnimationFrame(update);}}
 function sync(source){const x=source.scrollLeft;for(const el of [viewport,top,fixedTop])if(el!==source&&Math.abs(el.scrollLeft-x)>1)el.scrollLeft=x;schedule();}
 for(const el of [viewport,top,fixedTop])el.addEventListener('scroll',()=>sync(el),{passive:true});
 window.addEventListener('scroll',schedule,{passive:true});window.addEventListener('resize',measure);
 document.fonts?.ready.then(measure);measure();
})();
