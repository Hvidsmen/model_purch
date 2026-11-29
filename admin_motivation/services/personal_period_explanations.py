"""One period-aligned explanation area for shareholder personal premiums."""
from collections import defaultdict
from .reports_next import period_code


def enrich(display):
    goals=defaultdict(list);totals=[]
    for goal in display.get('goals_with_total',[]):
        if goal.get('is_total'):totals.append(goal)
        else:goals[period_code(goal.get('period',''))].append(goal)
    panels=[]
    for card in display.get('period_cards',[]):
        reasons=[*card.get('zero_reasons',[]),*[reason for item in card.get('type_totals',[]) for reason in item.get('zero_reasons',[])]]
        if card.get('explanation'):reasons.append(card['explanation'])
        panels.append(dict(code=card['code'],label='Годовая премия' if card['code']=='5' else card['label'],
                           goals=goals.get(card['code'],[]),reasons=list(dict.fromkeys(reasons)),is_total=False))
    if panels:
        panels.append(dict(code='total',label='Итого за выбранные периоды',goals=totals,
                           reasons=list(dict.fromkeys(display.get('zero_reasons',[]))),is_total=True))
    for panel in panels:
        panel['personal_plan']=any(g.get('personal_plan') for g in panel['goals'])
        panel['global_scope']=any(g.get('global_scope') for g in panel['goals'])
        panel['first_quarter']=any(g.get('first_quarter') for g in panel['goals'])
    display['personal_explanations']=panels
