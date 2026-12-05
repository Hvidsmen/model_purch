"""Links for the saved premium periods; a period code is not a sum of windows."""
PERIODS = (('1', '1 квартал'), ('2', '2 квартал (1–2)'), ('3', '3 квартал'),
           ('4', '4 квартал (1–4)'), ('5', 'Год'))


def period_tabs(query, selected):
    tabs = []
    for code, label in (('all', 'Все периоды'), *PERIODS):
        params = query.copy()
        for key in list(params):
            if key in ('export', 'page') or key.startswith('page_'):
                params.pop(key, None)
        params.setlist('period', [code])
        active = (not query.getlist('period') or query.getlist('period') == ['all']) if code == 'all' else list(selected) == [code]
        tabs.append({'label': label, 'code': code, 'url': '?' + params.urlencode(), 'active': active})
    return {'tabs': tabs, 'label': dict(PERIODS).get(selected[0], '') if len(selected) == 1 else ''}
