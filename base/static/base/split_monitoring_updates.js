(() => {
  const panel = document.getElementById('monitor-update');
  const byId = id => document.getElementById(id);
  const update = byId('monitor-update-start');
  update.form.addEventListener('submit', () => {
    update.disabled = true;
    update.textContent = 'Запускаем…';
  });
  if (!panel) return;
  let job = JSON.parse(document.getElementById('monitor-update-initial').textContent);
  const pending = state => ['queued', 'running'].includes(state);
  const active = () => pending(job.state) || pending(job.age_state);
  const labels = {queued:'В очереди', running:'Обновляется', completed:'Завершено', failed:'Ошибка'};
  function badge(id, state) {
    byId(id).dataset.state = state;
    byId(id).textContent = labels[state] || state;
  }
  const seconds = value => `${Math.max(0, Math.floor(value))} сек.`;
  function render() {
    document.getElementById('monitor-update-start').disabled = active();
    document.getElementById('monitor-package-start').disabled = active();
    document.getElementById('monitor-update-stage').textContent = job.stage;
    badge('monitor-update-state', job.state);
    byId('monitor-update-progress').hidden = !pending(job.state);
    if (job.age_state) {
      badge('age-state', job.age_state);
      byId('age-message').textContent = job.age_message || 'Получаем интерфейс отчёта из GitHub…';
      if (job.age_state === 'completed' && job.age_commit) {
        byId('age-version').textContent = job.age_commit.slice(0,12);
        if (byId('age-link')) byId('age-link').hidden = false;
      }
    }
    document.getElementById('monitor-update-message').textContent = job.message || '';
    document.getElementById('monitor-update-commit').textContent = job.source === 'package' ? 'ZIP SHA-256: ' + job.package_sha256 : (job.target_commit || 'определяется');
    const now = Date.now() / 1000;
    const end = job.finished_at ? Date.parse(job.finished_at) / 1000 : now;
    document.getElementById('monitor-update-time').textContent = 'Общее время: ' + seconds(end - Date.parse(job.started_at) / 1000);
    document.getElementById('monitor-update-steps').replaceChildren(...(job.steps || []).map(step => {
      const li = document.createElement('li');
      li.textContent = step.label + ' · ' + seconds((step.finished_at || now) - step.started_at);
      return li;
    }));
    document.getElementById('monitor-update-progress').value = job.state === 'completed' ? 5 : (job.steps || []).filter(step => step.finished_at).length;
  }
  async function poll() {
    if (!active()) return;
    try {
      const url = new URL(location.href); url.searchParams.set('run', panel.dataset.run); url.searchParams.set('status', '1');
      const response = await fetch(url, {credentials:'same-origin', headers:{Accept:'application/json'}, cache:'no-store'});
      if (!response.ok) throw new Error();
      job = await response.json();
      render();
      if (!active()) {
        clearInterval(timer);
        location.reload();
      }
    } catch (_) {
      document.getElementById('monitor-update-message').textContent = 'Не удалось проверить статус. Повторная проверка через 2 секунды.';
    }
    if (active()) setTimeout(poll, 2000);
  }
  render(); const timer = setInterval(() => { if (active()) render(); }, 1000); setTimeout(poll, 2000);
})();
