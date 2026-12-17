(() => {
  const card = document.querySelector('[data-main-job-monitor]');
  if (!card) return;
  const timing = card.querySelector('[data-main-job-timing]');
  const warning = card.querySelector('[data-main-job-warning]');
  const launch = card.querySelector('[value="run_main_job"]');
  const duration = seconds => Math.floor(seconds / 60) + ' мин ' + seconds % 60 + ' с';
  let previous, observedAt;
  async function refresh() {
    try {
      const response = await fetch(card.dataset.mainJobMonitor, {credentials: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout(15000)});
      if (!response.ok) throw new Error('status');
      const data = await response.json();
      card.querySelector('[data-main-job-stage]').textContent = data.stage;
      const active = ['queued', 'running'].includes(data.state);
      if (launch) launch.disabled = active || launch.dataset.configured !== 'yes';
      const key = [data.history[0]?.id, data.state, data.stage].join('/');
      if (key !== previous) {
        previous = key;
        observedAt = Date.now();
      }
      const age = data.progress_age_seconds;
      const unchanged = age ?? Math.floor((Date.now() - observedAt) / 1000);
      timing.hidden = !active;
      if (active) {
        const state = data.state === 'queued' ? 'Ожидает запуска' : 'В работе';
        const label = age == null ? 'Без изменений на странице' : 'С последнего прогресса';
        timing.textContent = state + ' ' + duration(data.elapsed_seconds) + ' · ' + label + ' ' +
          duration(unchanged) + ' · Статус проверен в ' + data.checked_at + ' МСК';
      }
      warning.hidden = !active || unchanged < 300;
      warning.textContent = warning.hidden ? '' :
        'Статус не менялся 5 минут или дольше. Проверьте процесс расчёта и ожидания SQL Server перед повторным запуском.';
      const history = card.querySelector('[data-main-job-history]');
      history.replaceChildren();
      for (const row of data.history) {
        const line = document.createElement('p');
        const link = document.createElement('a');
        link.href = row.url;
        link.textContent = row.created_at;
        line.append(link, document.createTextNode(' · ' + row.stage + (row.error ? ' · ' + row.error : '')));
        if (row.diagnostic) {
          const download = document.createElement('a');
          download.href = card.dataset.mainJobMonitor + '?diagnostic=' + encodeURIComponent(row.id);
          download.textContent = 'Скачать диагностику';
          line.append(' · ', download);
        }
        history.append(line);
      }
      if (!data.history.length) history.textContent = 'Запусков пока нет.';
    } catch (_) {
      warning.hidden = false;
      warning.textContent = 'Нет ответа от портала. Показан последний известный статус. Повторим проверку через 10 секунд.';
      if (launch) launch.disabled = true;
    } finally { window.setTimeout(refresh, 10000); }
  }
  refresh();
})();
