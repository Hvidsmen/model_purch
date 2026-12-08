"""Personal curator premiums over physical plan parts, with dated versions."""
from collections import defaultdict
from decimal import Decimal,ROUND_HALF_UP
from django.db.models import F
from ..models import CuratorEmployee,CuratorCoefficient,Subdivision,SalesPlanLine
from .director_comparison import DirectorIndex
from .sales_plans import number
from .subdivision_scope import included
from .motivation_exclusions import amounts_for
from .individual_rules import plan_amounts
from types import SimpleNamespace


class PlanCurators:
    def __init__(self,scenario,versions):
        self.local={};self.global_=defaultdict(list)
        branches=list(Subdivision.all_objects.all())
        by_key={b.subdivision_key:b for b in branches}
        by_name=defaultdict(list)
        for b in branches:by_name[b.subdivision_name].append(b)
        assigned=defaultdict(list)
        pairs=CuratorEmployee.subdivisions.through.objects.filter(curatoremployee__is_archived=False).values_list('subdivision_id','curatoremployee_id','curatoremployee__full_name')
        for branch,employee,name in pairs:assigned[branch].append((employee,name))
        exceptions=set(CuratorEmployee.included_excluded_2027.through.objects.filter(curatoremployee__is_archived=False,subdivision__curators=F('curatoremployee_id')).values_list('curatoremployee_id','subdivision_id'))
        indices={}
        for line in scenario.lines.exclude(subdivision='').only('pk','plan_date','subdivision','source_subdivisions','segment_amounts','planning_group_sales','group','brand','amount_usd').order_by('pk').iterator(chunk_size=1000):
            version=next((v for v in reversed(versions) if v.effective_from<=line.plan_date),None)
            if version is not None and version.pk not in indices:
                indices[version.pk]=DirectorIndex([v.pk for v in versions if v.effective_from<=line.plan_date],local=True,coefficient_model=CuratorCoefficient,merge_aliases=False)
            index=indices.get(version.pk) if version else None
            records=[]
            parts=line.source_subdivisions or {line.subdivision:{'amount':str(line.amount_usd),'segments':line.segment_amounts,'subdivision_name':line.subdivision}}
            for source,part in parts.items():
                branch=by_key.get(source)
                if branch is None:
                    candidates=by_name.get(part.get('subdivision_name',line.subdivision),[])
                    if len(candidates)==1:branch=candidates[0]
                if branch is None:continue
                for employee,name in assigned[branch.pk]:
                    if index is None or (index.scope_key(branch.subdivision_key),employee) not in index.table_minimum:continue
                    if not included(branch.subdivision_name) and not (line.plan_date.year==2027 and (employee,branch.pk) in exceptions):continue
                    scoped_line=SimpleNamespace(plan_date=line.plan_date,planning_group_sales=line.planning_group_sales,segment_amounts=part['segments'],source_subdivisions={source:part})
                    bases=plan_amounts(version,name,branch.subdivision_key,'Кураторы',scoped_line)
                    values,origin=index.coefficients(version.pk if version else None,branch.subdivision_key,employee,line.planning_group_sales,line.group,line.brand)
                    value=sum((v*b for v,b in zip(values,bases)),Decimal(0)).quantize(Decimal('.000001'),rounding=ROUND_HALF_UP)
                    records.append(dict(employee_id=employee,employee_name=name,subdivision=branch.subdivision_key,version_id=version.pk if version else None,coefficients=list(map(str,values)),segment_amounts=list(map(str,bases)),motivation=str(value),source=origin,missing=origin=='missing' and any(bases)))
            self.local[line.pk]=records
            self.global_[self.identity(line)].extend(records)
        existing=set(scenario.lines.filter(subdivision='').values_list('plan_date','planning_group_sales','group','brand'))
        # An excluded-only classification contributes curator pay, but no common
        # turnover or DDP. Keep it visible without inventing a sales base.
        for key,records in self.global_.items():
            if key not in existing and records:
                day,pg,group,brand=key
                SalesPlanLine.objects.create(scenario=scenario,subdivision='',plan_date=day,planning_group_sales=pg,group=group,brand=brand,amount_usd=0,amount_ddp_usd=0,segment_amounts={f'O{i}':'0' for i in range(5)})

    @staticmethod
    def identity(line):return (line.plan_date,line.planning_group_sales,line.group,line.brand)

    def calculate(self,line):
        records=self.local.get(line.pk,[]) if line.subdivision else self.global_.get(self.identity(line),[])
        total=sum((number(r['motivation']) for r in records),Decimal(0))
        return total,{'employees':records,'motivation':str(total)}
