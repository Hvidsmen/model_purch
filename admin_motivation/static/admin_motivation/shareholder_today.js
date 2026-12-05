(() => {
    const root = document.querySelector('[data-today-report]');
    if (!root) return;
    const tabs = [...root.querySelectorAll('[data-today-tab]')];
    function select(tab, focus = false) {
        if (tab.dataset.todayTab === 'today-forecast' && root.dataset.todayLoaded === 'no') {
            window.location.assign(root.dataset.todayForecastUrl);
            return;
        }
        tabs.forEach(item => {
            const active = item === tab;
            item.setAttribute('aria-selected', String(active));
            item.tabIndex = active ? 0 : -1;
            const panel = document.getElementById(item.dataset.todayTab);
            if (panel) panel.hidden = !active;
        });
        if (focus) tab.focus();
    }
    const products = root.querySelector('[data-today-products-url]');
    products?.addEventListener('toggle', () => {
        if (products.open) window.location.assign(products.dataset.todayProductsUrl);
    });
    if (root.dataset.todaySection === 'forecast') select(tabs.find(tab => tab.dataset.todayTab === 'today-forecast'));
    tabs.forEach((tab, index) => {
        tab.addEventListener('click', () => select(tab));
        tab.addEventListener('keydown', event => {
            let target;
            if (event.key === 'ArrowRight') target = tabs[(index + 1) % tabs.length];
            if (event.key === 'ArrowLeft') target = tabs[(index + tabs.length - 1) % tabs.length];
            if (event.key === 'Home') target = tabs[0];
            if (event.key === 'End') target = tabs[tabs.length - 1];
            if (target) { event.preventDefault(); select(target, true); }
        });
    });
})();
