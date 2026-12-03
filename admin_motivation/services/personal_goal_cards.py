"""Combine equal Q4/year target cards for display, without merging premiums."""
from .reports_next import period_code

FIELDS=('kind','branch','author','plan','fact','ratio','remaining','threshold','threshold_remaining',
        'under_threshold','personal_plan','global_scope','first_quarter','reward_at_target','reward_reason')


def combined(goals):
    goals=list(goals or [])
    pairs={}
    for index,goal in enumerate(goals):
        if goal.get('is_total') or goal.get('plan') is None or goal.get('fact') is None:continue
        label=str(goal.get('period') or '')
        year,label=label.rsplit(' · ',1) if ' · ' in label else (str(goal.get('year') or ''),label)
        code=period_code(label)
        if code not in ('4','5'):continue
        key=(year,*(goal.get(field) for field in FIELDS))
        pairs.setdefault(key,{'4':[],'5':[]})[code].append(index)
    merged={};hidden=set()
    for pair in pairs.values():
        # Ambiguous duplicates are left intact rather than silently discarded.
        if len(pair['4'])!=1 or len(pair['5'])!=1:continue
        fourth,annual=pair['4'][0],pair['5'][0]
        at=min(fourth,annual)
        label=str(goals[fourth].get('period') or '')
        prefix=label.rsplit(' · ',1)[0]+' · ' if ' · ' in label else ''
        merged[at]={**goals[fourth],'period':prefix+'IV квартал и год','column_span':2}
        hidden.update((fourth,annual))
    return [merged[index] if index in merged else goal for index,goal in enumerate(goals)
            if index in merged or index not in hidden]
