/* One vertical page scroll, with a noninteractive mirror of the table heading. */
(() => {
 document.querySelectorAll('.how-person .how-table').forEach(table => {
  const viewport=table.parentElement, head=table.tHead;
  if(!head)return;
  const floating=document.createElement('div');
  floating.className='how-floating';floating.hidden=true;floating.setAttribute('aria-hidden','true');
  table.closest('.how-page').append(floating);
  const copy=table.cloneNode(false);copy.append(head.cloneNode(true));floating.append(copy);
  let pending=false;
  function update(){
   pending=false;
   const frame=viewport.getBoundingClientRect(),rect=table.getBoundingClientRect(),header=head.getBoundingClientRect();
   floating.hidden=!(header.top<0&&rect.bottom>0&&header.height>0&&frame.width>0);
   if(floating.hidden)return;
   Object.assign(floating.style,{left:(frame.left+viewport.clientLeft)+'px',top:Math.min(0,rect.bottom-header.height)+'px',width:viewport.clientWidth+'px',height:header.height+'px'});
   Object.assign(copy.style,{width:rect.width+'px',minWidth:rect.width+'px',transform:`translateX(${-viewport.scrollLeft}px)`});
   [...head.rows[0].cells].forEach((cell,i)=>{
    const width=cell.getBoundingClientRect().width+'px';
    Object.assign(copy.tHead.rows[0].cells[i].style,{width,minWidth:width,maxWidth:width});
   });
  }
  function schedule(){if(!pending){pending=true;requestAnimationFrame(update);}}
  window.addEventListener('scroll',schedule,{passive:true,capture:true});
  window.addEventListener('resize',schedule);
  new ResizeObserver(schedule).observe(table);new ResizeObserver(schedule).observe(viewport);
  document.fonts?.ready.then(schedule);schedule();
 });
})();
