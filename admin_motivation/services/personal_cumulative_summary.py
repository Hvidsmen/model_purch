"""Cumulative personal totals from saved period amounts, without payout recomputation."""
def enrich(display,ledger,query,run):
    from . import shareholder_reports as reports
    from .reports_next_presenter import present
    from .shareholder_original_rules import enrich as original_enrich
    from .minimum_plan_premium import enrich as minimum_enrich
    codes=query.getlist('period') or [column['code'] for column in display.get('period_columns',[])]
    if not codes:return
    if '5' in codes:
        year=next((card for card in display.get('period_cards',[]) if card['code']=='5'),None)
        if year is not None:
            for field in ('annual_accrual','potential_bonus'):
                display[field]=year.get(field)
            for item in display.get('type_totals',[]):
                annual_kind=next((value for value in year.get('type_totals',[]) if value['kind']==item['kind']),None)
                if annual_kind is not None:
                    for field in ('annual_accrual','potential_bonus'):item[field]=annual_kind.get(field)
    end=max(int(code) for code in codes)
    cumulative=[str(code) for code in range(1,end+1)] if query.getlist('period') else codes
    if set(cumulative)==set(codes):
        summary={key:value for key,value in display.items() if key!='cumulative'}
    else:
        params=query.copy();params.setlist('period',cumulative)
        data=reports.data_for(run,params,detailed=False,include_forecast=False,include_products=False,
                              forecast_audit=False,personal=True,include_minimum=True,minimum_summary=True)
        summary=present('registry',data,data,cumulative)
        original_enrich(summary,data)
        minimum_enrich(summary,data)
    # Year catchup is the full annual catchup already represented in Q2–Q4;
    # use that single saved reference instead of summing it twice.
    if end==5:
        year=next((card for card in summary.get('period_cards',[]) if card['code']=='5'),None)
        if year is not None:
            summary['potential_bonus']=year.get('potential_bonus')
            summary['annual_accrual']=year.get('annual_accrual')
    summary['label']='Итого за год' if end==5 else 'Итого за ('+', '.join(cumulative)+' кв.)'
    display['cumulative']=summary
