/* Keep horizontal scrolling local, and vertical scrolling on the page. */
(() => {
 const page=document.querySelector('.nr-deals-page');if(!page)return;
 const floating=document.createElement('div');floating.className='nr-page nr-deals-page deal-floating-header';floating.hidden=true;document.body.append(floating);
 const sources=new Map();let pending=false,current=null,copy=null,dirty=true;
 function register(){
  page.querySelectorAll('.nr-deal-table,.nr-partner-head').forEach(element=>{
   if(floating.contains(element)||sources.has(element))return;
   const head=element.matches('table')?element.tHead:element;if(!head)return;
   const frame=element.parentElement;
   sources.set(element,{element,head,frame});
   new ResizeObserver(schedule).observe(element);
   new MutationObserver(()=>{if(current?.element===element)dirty=true;schedule();}).observe(head,{attributes:true,childList:true,subtree:true});
  });schedule();
 }
 function update(){
  pending=false;let active=null;
  for(const source of sources.values()){
   const header=source.head.getBoundingClientRect(),body=source.element.matches('table')?source.element:source.frame;
   const rect=body.getBoundingClientRect();
   if(header.height&&header.top<0&&rect.bottom>header.height&&source.frame.clientWidth&&(!active||header.top>active.top))active={...source,top:header.top};
  }
  floating.hidden=!active;if(!active){current=null;return;}
  if(current?.element!==active.element||dirty){
   current=active;dirty=false;
   if(active.element.matches('table')){copy=active.element.cloneNode(false);copy.append(active.head.cloneNode(true));}
   else copy=active.head.cloneNode(true);
   floating.replaceChildren(copy);
  }
  const frame=active.frame.getBoundingClientRect(),rect=active.element.getBoundingClientRect(),height=active.head.getBoundingClientRect().height;
  Object.assign(floating.style,{left:(frame.left+active.frame.clientLeft)+'px',width:active.frame.clientWidth+'px',height:height+'px'});
  Object.assign(copy.style,{width:rect.width+'px',minWidth:rect.width+'px',maxWidth:rect.width+'px',boxSizing:'border-box',transform:`translateX(${-active.frame.scrollLeft}px)`});
  if(active.element.matches('table')){
   copy.style.tableLayout='fixed';
   [...active.head.rows[0].cells].forEach((cell,i)=>{
    const computed=getComputedStyle(cell),width=cell.getBoundingClientRect().width+'px';Object.assign(copy.tHead.rows[0].cells[i].style,{width,minWidth:width,maxWidth:width,font:computed.font,padding:computed.padding,lineHeight:computed.lineHeight,transform:getComputedStyle(cell).position==='sticky'?`translateX(${active.frame.scrollLeft}px)`:''});
   });
  }else{const computed=getComputedStyle(active.head);Object.assign(copy.style,{gridTemplateColumns:computed.gridTemplateColumns,font:computed.font,padding:computed.padding,gap:computed.gap});}
 }
 function schedule(){if(!pending){pending=true;requestAnimationFrame(update);}}
 window.addEventListener('scroll',schedule,{passive:true,capture:true});window.addEventListener('resize',schedule);
 page.addEventListener('change',schedule);page.addEventListener('toggle',schedule,true);
 new MutationObserver(records=>{if(records.some(r=>!floating.contains(r.target)))register();}).observe(page,{childList:true,subtree:true});
 document.fonts?.ready.then(schedule);register();
})();
