"""Premium display currency defaults and role restrictions for 2026 reports."""
from base.access import role_for,BRANCH_DIRECTOR,POLITICIAN


def apply(user,query):
    rub_only=role_for(user,'motivation') in (BRANCH_DIRECTOR,POLITICIAN)
    if rub_only or not query.get('currency'):query['currency']='RUB'
    return ('RUB',) if rub_only else ('RUB','USD')
