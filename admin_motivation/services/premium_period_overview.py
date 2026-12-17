"""Links for the saved premium periods; a period code is not a sum of windows."""
PERIODS = (('1', '1 квартал'), ('2', '2 квартал (1–2)'), ('3', '3 квартал'),
           ('4', '4 квартал (1–4)'), ('5', 'Год'))


def period_tabs(query, selected):
    selected = set(selected)
    tabs = []
    for code, label in PERIODS:
        params = query.copy()
        for key in list(params):
            if key in ('export', 'page') or key.startswith('page_'):
                params.pop(key, None)
        active = code in selected
        if code == '5' or '5' in selected:
            next_selected = {code}
        else:
            next_selected = selected - {code} if active and len(selected) > 1 else selected | {code}
        params.setlist('period', [value for value, _ in PERIODS if value in next_selected])
        tabs.append({'label': label, 'code': code, 'url': '?' + params.urlencode(), 'active': active})
    return {'tabs': tabs, 'label': ', '.join(label for code, label in PERIODS if code in selected)}


def default_period(run):
    quarter=(run.as_of.month-1)//3+1
    available=sorted(int(code) for code in run.quarters if 1<=int(code)<=4)
    if quarter in available:return str(quarter)
    earlier=[code for code in available if code<=quarter]
    return str(max(earlier) if earlier else min(available)) if available else '5'
