(() => {
 const form=document.getElementById('portal-user-form');
 if(!form)return;
 const snapshot=()=>JSON.stringify([...new FormData(form)].filter(([key])=>key!=='csrfmiddlewaretoken'));
 const original=snapshot();
 const invite = document.getElementById('portal-invite');
 invite?.addEventListener('submit', () => { invite.querySelector('button').disabled = true; });
 const refresh = () => {
  const dirty = snapshot() !== original || form.dataset.restored === 'yes';
  const note = document.getElementById('access-pending-note');
  if (note) note.hidden = !dirty;
  if (invite) {
   invite.querySelector('button').disabled = dirty;
   invite.querySelector('p:last-child').hidden = !dirty;
  }
  form.dataset.dirty = dirty ? 'yes' : 'no';
 };
 form.addEventListener('input',refresh);form.addEventListener('change',refresh);
})();

document.querySelectorAll('.list-invite').forEach(form => {
 form.addEventListener('submit', async event => {
  event.preventDefault();
  const button = form.querySelector('button');
  if (button.disabled) return;
  const status = form.querySelector('[role=status]');
  button.disabled = true;
  status.className = '';
  status.textContent = 'Отправляем…';
  try {
   const response = await fetch(window.location.href, {
    method: 'POST', body: new FormData(form), headers: {Accept: 'application/json'}
   });
   if (!response.ok) throw new Error();
   const data = await response.json();
   status.className = data.level;
   status.textContent = data.message;
  } catch {
   status.className = 'error';
   status.textContent = 'Не удалось подтвердить отправку. Проверьте соединение.';
  } finally {
   button.disabled = false;
  }
 });
});
