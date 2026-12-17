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

(() => {
    const card = document.querySelector('.today-catchup');
    const panel = document.getElementById('today-plan-details');
    if (!card || !panel) return;
    document.body.append(panel);
    let timer, pinned = false;
    function position() {
        if (panel.hidden) return;
        const rect = card.getBoundingClientRect();
        const width = document.documentElement.clientWidth;
        const {offsetWidth: w, offsetHeight: h} = panel;
        const left = rect.right + w + 24 <= width ? rect.right + 12 :
            rect.left >= w + 24 ? rect.left - w - 12 : (width - w) / 2;
        const below = left < rect.right && left + w > rect.left;
        panel.style.left = left + 'px';
        panel.style.top = Math.max(12, Math.min(innerHeight - h - 12, below ? rect.bottom + 8 : rect.top)) + 'px';
    }
    function open() {
        clearTimeout(timer);
        panel.hidden = false;
        card.setAttribute('aria-expanded', 'true');
        position();
    }
    function close() {
        clearTimeout(timer);
        pinned = false;
        panel.hidden = true;
        card.setAttribute('aria-expanded', 'false');
        if (panel.contains(document.activeElement)) card.focus({preventScroll:true});
    }
    function leave(event) {
        if (!pinned && event.pointerType === 'mouse' && !panel.contains(document.activeElement))
            timer = setTimeout(close, 240);
    }
    card.addEventListener('pointerenter', event => { if (event.pointerType === 'mouse' && innerWidth > 680) open(); });
    card.addEventListener('pointerleave', leave);
    panel.addEventListener('pointerenter', () => clearTimeout(timer));
    panel.addEventListener('pointerleave', leave);
    card.addEventListener('click', () => {
        if (pinned) return close();
        pinned = true;
        open();
    });
    card.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            open();
            panel.focus({preventScroll:true});
        }
    });
    panel.querySelector('button').addEventListener('click', close);
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !panel.hidden) close();
    });
    function outside(event) {
        if (!panel.hidden && !panel.contains(event.target) && !card.contains(event.target)) close();
    }
    document.addEventListener('pointerdown', outside);
    document.addEventListener('focusin', outside);
    window.addEventListener('resize', position);
    window.addEventListener('scroll', position, true);
})();
