from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django import template
register = template.Library()


@register.filter
def report_money(value):
    if value is None: return '—'
    try: return f'{Decimal(str(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP):,}'.replace(',', '\u00a0')
    except (InvalidOperation, ValueError): return '—'


@register.filter
def report_percent(value):
    if value is None: return '—'
    try: return f'{Decimal(str(value))*100:.2f}'.replace('.', ',')+'%'
    except (InvalidOperation, ValueError): return '—'


@register.filter
def report_rate_percent(value):
    """Readable coefficient percentage, with up to four decimal places."""
    if value is None:return '—'
    try:
        amount=(Decimal(str(value))*100).quantize(Decimal('0.0001'),rounding=ROUND_HALF_UP)
        if not amount.is_finite():return '—'
        text=format(amount,'f').rstrip('0').rstrip('.')
        return ('0' if amount==0 else text).replace('.',',')+'%'
    except (InvalidOperation,ValueError,TypeError):return '—'


@register.filter
def report_raw_percent(value):
    if value is None: return '—'
    try: return f'{Decimal(str(value)):.2f}'.replace('.', ',')+'%'
    except (InvalidOperation, ValueError): return '—'


@register.filter
def report_cash(value):
    """Two decimal places for payroll review; legacy report rounding is unchanged."""
    if value is None:
        return '—'
    try:
        amount = Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return f'{amount:,.2f}'.replace(',', '\u00a0').replace('.', ',')
    except (InvalidOperation, ValueError):
        return '—'


@register.filter
def report_kind_order(rows):
    """Keep premium tabs and execution bases in the same business order."""
    order = {name: index for index, name in enumerate(('Политики', 'Продажи', 'Директора', 'Кураторы'))}
    return sorted(rows or [], key=lambda row: (order.get(row.get('kind'), len(order)), str(row.get('kind') or '')))


@register.filter
def shareholder_period_label(value):
    from ..services.reports_next import period_code
    code=period_code(str(value or ''))
    if code=='1':return '1 кв. (100% выплата)'
    if code=='4':return '4 квартал(1-4 кв)'
    return value


@register.filter
def combined_goal_cards(goals):
    from ..services.personal_goal_cards import combined
    return combined(goals)


@register.filter
def without_kind_prefix(value):
    text=str(value or '')
    for kind in ('Политики','Продажи','Директора','Кураторы'):
        prefix=kind+' · '
        if text.startswith(prefix):return text[len(prefix):]
    return text


@register.filter
def goal_failed_conditions(goal,conditions):
    """Place failed gates under their period, including the combined Q4/year card."""
    from ..services.reports_next import period_code
    if goal.get('is_total'):return []
    codes={'4','5'} if goal.get('column_span')==2 else {period_code(goal.get('period',''))}
    return [condition for condition in (conditions or [])
            if codes.intersection(condition.get('codes') or [condition.get('code')])
            and all(not goal.get(key) or goal[key]==condition.get(key) for key in ('kind','branch','author'))]


@register.filter
def manager_detail_tree(nodes):
    """Only fields consumed by manager_detail.js; formula trees stay server-side."""
    return [{**{key:node[key] for key in ('label','level','values','unallocated') if key in node},
             'children':manager_detail_tree(node.get('children',[]))} for node in nodes]


@register.filter
def target_failed_conditions(target,conditions):
    """Align detailed report warnings with the card's quarter/year window."""
    from ..services.reports_next import period_code
    code=str(target.get('code') or period_code(target.get('label','')))
    codes={'4','5'} if 'годовая часть' in str(target.get('display_label') or target.get('label','')) else {code}
    return [condition for condition in (conditions or [])
            if codes.intersection(condition.get('codes') or [condition.get('code')])]


@register.filter
def row_failed_conditions(row,conditions):
    return [condition for condition in (conditions or [])
            if all(not row.get(field) or row[field]==condition.get(key)
                   for field,key in (('kind','kind'),('subdivision','branch'),('author','author'))) ]


@register.filter
def query_values(query,name):
    return query.getlist(name) if hasattr(query,'getlist') else [query[name]] if query and query.get(name) else []


@register.filter
def visible_individual_rules(rows,query):
    if not isinstance(rows,list):return []
    return [row for row in rows if all(not query.getlist(field) or row.get(key) in query.getlist(field)
            for field,key in (('author','author'),('subdivision','subdivision'),('type','kind')))]
