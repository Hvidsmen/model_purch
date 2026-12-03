"""One vocabulary and visibility rule for before-distribution premium fields."""
ACCRUED='Начислено до распределения'
MINIMUM='Мин. премия при 100% плана'
ANNUAL='В годовую премию'
POTENTIAL='+ к годовой при вып. плана'
BONUS='Доплата к выплате'


def fields(accrued,minimum,annual=None,potential=None,bonus=None,*,code=None,original=False,summary=False):
    result=[dict(label=ACCRUED,value=accrued,primary=True),dict(label=MINIMUM,value=minimum)]
    if code!='5':result.append(dict(label=ANNUAL,value=annual))
    if original and not summary and accrued==0:result.append(dict(label=POTENTIAL,value=potential))
    if original and code=='5':result.append(dict(label=BONUS,value=bonus))
    return result
