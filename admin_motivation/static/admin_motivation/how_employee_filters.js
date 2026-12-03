/* Cascade only authorized branch / motivation / employee choices, locally. */
(() => {
 const form=document.querySelector('.how-filters'),data=document.getElementById('how-employee-links');
 if(!form||!data)return;
 const links=JSON.parse(data.textContent),branch=form.elements.namedItem('subdivision'),kind=form.elements.namedItem('type'),author=form.elements.namedItem('author');
 function options(select,values,prompt,selected){
  select.replaceChildren(new Option(prompt,''),...values.map(value=>new Option(value,value)));
  select.value=values.includes(selected)?selected:'';
 }
 function update(resetAuthor){
  const selectedKind=kind.value,selectedAuthor=resetAuthor?'':author.value;
  const groups=links[branch.value]||{};
  options(kind,Object.keys(groups),'Выберите вид коэффициента',selectedKind);
  options(author,groups[kind.value]||[],'Выберите сотрудника',selectedAuthor);
 }
 branch.addEventListener('change',()=>update(true));
 kind.addEventListener('change',()=>update(true));
 window.addEventListener('pageshow',()=>update(false));
 update(false);
})();
