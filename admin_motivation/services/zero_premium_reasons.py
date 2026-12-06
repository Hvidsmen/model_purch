"""Explain zero shareholder premiums using frozen payout inputs, never a forecast."""
from collections import defaultdict
from decimal import Decimal
from .premium_forecast import number
from .reports_next import period_code
from .coefficient_totals import performance
from .personal_execution import NAMES

ZERO=Decimal(0)
FORMULAS={'Марка(Бренд)':('ГруппаПлановПродаж','ГруппаТоваров','Марка'),
          'Группа товаров':('ГруппаПлановПродаж','ГруппаТоваров'),
          'Группа планов продаж':('ГруппаПлановПродаж',),'Подразделение':()}


def percent(value,digits=2):
    text=format(value*100,'.'+str(digits)+'f')
    return (text.rstrip('0').rstrip('.') if digits!=2 else text.removesuffix('.00')).replace('.',',')+'%'


def owner(row):
    return (row.get('Подразделение') or '—',row.get('АвторСделки') or '—',str(row.get('Год')))


def unique_ratio(rows,zero=False):
    values=set()
    for row in rows:
        plan,fact=number(row.get('plan')),number(row.get('fact'))
        if plan is None and fact is None:return None  # No saved execution window, not a missing target.
        from .plan_execution import execution
        value=execution(plan,fact)
        values.add(value)
    return next(iter(values)) if len(values)==1 else None


class Reasons:
    def __init__(self,run,kind,raw,selected,department,kind_base,currency='USD'):
        self.currency=currency
        self.run=run;self.kind=kind;self.raw=defaultdict(list);self.selected=defaultdict(list)
        self.department=department;self.kind_base=kind_base;self.personal={};self.personal_inputs={};self.failed={};self.threshold=Decimal(run.configuration['payout_threshold'])
        self.regional=(kind=='Политики' and run.metadata.get('regional_rule')=='rostov-piter-policy-plans-2026-v1')
        for r in raw:self.raw[owner(r)].append(r)
        for r in selected:self.selected[(*owner(r),period_code(r.get('КварталМотивации')))].append(r)

    def failures_for(self,branch,author,year,code):
        return self.failed.get((branch,author,str(year),code),[])

    def get(self,branch,author,year,code,paid):
        self.failed[branch,author,str(year),code]=[]
        if paid!=0:return []
        from .version_thresholds import period_value
        threshold=period_value({'payout_threshold':self.threshold,'payout_threshold_timeline':self.run.configuration.get('payout_threshold_timeline',[]),'payout_threshold_as_of':str(self.run.as_of)},year,code)
        key=(branch,author,str(year));source=self.selected.get((*key,code),[])
        suffix='RUR' if self.currency=='RUB' else 'USD'
        possible=sum((number(r.get('СуммаМотивации'+suffix)) or ZERO for r in source),ZERO)
        raw_paid=sum((number(r.get('СуммаМотивации'+suffix+'УчетПроцента')) or ZERO for r in source),ZERO)
        prefix=self.kind+' · '+branch+' · '+author+': '
        if raw_paid and source:return [prefix+'применённая поправка руководителя обнулила премию.']
        if not possible:
            if any((number(r.get('СуммаМотивацииUSD')) or ZERO)>0 for r in source) and any((number(r.get('СуммаМотивацииUSD')) or ZERO)<0 for r in source):
                return [prefix+'положительные и отрицательные начисления взаимно компенсируются.']
            return [prefix+'нет расчётной премии на текущих отгрузках; непройденный порог не установлен.']
        if code=='1':return [prefix+'I квартал выплачивается без проверки плана; нулевая сумма не связана с порогом.']
        regional=self.regional and branch in ('Д-Питер','Д-Ростов')
        result=[];failed_seen=set()
        # Separate Q1–Q3 projections cannot reconstruct a combined Q4/year
        # personal/type base for Moscow+TT. Do not attribute a failure to it.
        native_base_known=not (getattr(self.run,'scenario','combined')=='separate' and code in ('4','5') and branch in ('Д-Москва','ТЕРМОТРЕЙД'))
        def add(label,value,personal=False,inputs=()):
            if value is not None and value<threshold:
                actual=percent(value,6) if percent(value)==percent(threshold) else percent(value)
                context=prefix if personal else self.kind+' · '+branch+': '
                result.append(context+'не пройден '+label+': '+actual+' при требуемых '+percent(threshold)+'.')
                from .plan_execution import inputs as execution_inputs
                pairs={execution_inputs(r.get('plan'),r.get('fact')) for r in inputs}
                plan,fact=next(iter(pairs)) if len(pairs)==1 else (None,None)
                remaining=max(plan*threshold-fact,ZERO) if plan is not None and plan>0 and fact is not None else None
                title=('План подразделения' if label=='порог подразделения' else 'Личный план' if label=='порог личного плана'
                       else 'План по формуле '+label.removeprefix('порог формулы ') if label.startswith('порог формулы') else 'План отдела')
                failure_key=(title,plan,fact,threshold)
                if failure_key not in failed_seen:
                    failed_seen.add(failure_key)
                    self.failed[branch,author,str(year),code].append({'label':title,'remaining':remaining,
                        'small_remaining':remaining is not None and ZERO<remaining<Decimal('.01'),
                        'no_fact':len(pairs)==1 and fact==ZERO,
                        'plan':plan,'fact':fact,'threshold':threshold,'branch':branch,'kind':self.kind,'author':author,'code':code})

        def matching(rows):return [r for r in rows if r.get('subdivision')==branch and str(r.get('year'))==str(year) and period_code(r.get('period'))==code]
        department_inputs=matching(self.department)
        kind_inputs=matching(self.kind_base)
        department=unique_ratio(department_inputs,zero=regional)
        kind_base=unique_ratio(kind_inputs,zero=regional)
        from .shareholder_regions import GATE_VERSION,gate_version
        policy_three=gate_version(self.run)==GATE_VERSION
        if regional and not policy_three:add('порог подразделения',department,inputs=department_inputs)
        if native_base_known and (not regional or self.run.metadata.get('regional_gate_version')=='four-checks-v1' or policy_three):
            add('порог '+NAMES.get(self.kind,self.kind.casefold()),kind_base,inputs=kind_inputs)
        if (key,code) not in self.personal:
            original=self.run.configuration.get('rule')=='shareholder-original-2026-v2'
            base=performance(self.raw[key],self.kind,[code],original_rules=original) if native_base_known else []
            self.personal_inputs[key,code]=[r for r in base if period_code(r['period'])==code]
            self.personal[key,code]=unique_ratio(self.personal_inputs[key,code],zero=regional)
        add('порог личного плана',self.personal[key,code],True,inputs=self.personal_inputs[key,code])
        scopes=defaultdict(list)
        for r in source:
            # A zero rate/no shipment cannot prove a failed threshold.
            if not (number(r.get('СуммаМотивацииUSD')) or ZERO):continue
            formula=r.get('VariationCalculate') or ''
            if formula in FORMULAS:
                scope=tuple(r.get(f) or '—' for f in FORMULAS[formula]);scopes[formula,scope].append(r)
            elif formula=='Подразделение(Глобально)':
                add('порог формулы «Подразделение(Глобально)»',department if regional and not policy_three else kind_base if native_base_known else None,True,inputs=department_inputs if regional and not policy_three else kind_inputs if native_base_known else [])
        for (formula,scope),items in scopes.items():
            values=[{'plan':r.get('СуммаПланUSD'),'fact':r.get('СуммаОтгрузокUSD')} for r in items]
            add('порог формулы «'+formula+'»'+(' ('+' / '.join(scope)+')' if scope else ''),unique_ratio(values,zero=regional),True,inputs=values)
        return list(dict.fromkeys(result)) or [prefix+'в сохранённом снимке недостаточно данных для определения непройденной проверки.']


def enrich(display,ledger):
    if not ledger.get('shareholder_forecast'):return
    def collect(rows):
        rows=list(rows)
        messages=list(dict.fromkeys(message for row in rows if row['amount']==0 for message in row.get('zero_reasons',[])))
        if not messages and any(r['amount']>0 for r in rows) and any(r['amount']<0 for r in rows):
            messages=['Положительные и отрицательные премии взаимно компенсируются.']
        return messages
    for card in display['period_cards']:
        selected=[r for r in ledger['rows'] if r['code']==card['code']]
        card['zero_reasons']=collect(selected) if card['amount']==0 else []
        for item in card['type_totals']:
            item['zero_reasons']=collect(r for r in selected if r['kind']==item['kind']) if item['total']==0 else []
    display['zero_reasons']=collect(ledger['rows']) if display['total']==0 else []
