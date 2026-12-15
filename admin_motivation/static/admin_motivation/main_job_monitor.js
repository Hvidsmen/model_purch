(() => {
  const card = document.querySelector('[data-main-job-monitor]');
  if (!card) return;
  async function refresh() {
    try {
      const response = await fetch(card.dataset.mainJobMonitor, {credentials: 'same-origin'});
      if (!response.ok) throw new Error('status');
      const data = await response.json();
      card.querySelector('[data-main-job-stage]').textContent = data.stage;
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
      card.querySelector('[data-main-job-stage]').textContent = 'Не удалось обновить статус. Повторяем…';
    } finally { window.setTimeout(refresh, 10000); }
  }
  refresh();
})();
