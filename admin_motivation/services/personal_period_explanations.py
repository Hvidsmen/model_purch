"""One period-aligned explanation area for shareholder personal premiums."""
from collections import defaultdict
from .reports_next import period_code


def enrich(display,ledger=None):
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
    if ledger is not None:
        conditions=failed_conditions(ledger)
        for panel in panels:
            panel['failed_conditions']=[condition for condition in conditions if panel['is_total'] or panel['code'] in condition['codes']]
            panel['reasons']=[reason for reason in panel['reasons'] if '%' not in reason]
    display['personal_explanations']=panels


def failed_conditions(ledger):
    """Only proven failed gates; repeated bases are displayed once per window."""
    labels={'1':'1 квартал','2':'2 квартал(1-2 кв)','3':'3 квартал','4':'4 квартал(1-4 кв)','5':'Год'}
    result=[];seen={}
    for row in ledger.get('rows',[]):
        for condition in row.get('failed_conditions',[]):
            code=condition['code']
            # Q4 and year often refer to the same full-year execution gate.
            key=tuple(condition.get(k) for k in ('label','plan','fact','threshold','branch','kind','author'))+('annual' if code in ('4','5') else code,)
            if key in seen:
                existing=result[seen[key]]
                if code not in existing['codes']:
                    existing['codes'].append(code)
                    existing['period']='4 квартал(1-4 кв) и год'
                continue
            seen[key]=len(result)
            result.append({**condition,'period':labels.get(code,code),'codes':[code]})
    return result
