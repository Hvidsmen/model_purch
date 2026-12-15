"""Small, replaceable adjustments. Never overwrite the frozen source amounts."""
from collections import defaultdict
from decimal import Decimal
from ..models import DistributionPaymentRead, PremiumDistribution, ShareholderPeriodRead
from .published_periods import MONEY, TAGS


def prepare_batch(instance):
    from .premium_distribution import cash
    batch = PremiumDistribution.objects.get(pk=instance.pk)
    batch.prepared_payments.all().delete()
    revision = None
    if batch.state == 'completed':
        totals = defaultdict(lambda: [Decimal(0),Decimal(0)])
        regular = 'annual' if int(batch.period)==5 else 'quarter'
        for line in batch.rows:
            if not line.get('author'):
                continue
            amounts = totals[line['kind'],line['author']]
            if line['payment'] in (regular,'catchup'):
                amounts[int(line['payment']=='catchup')] += cash(line['amount'])
        DistributionPaymentRead.objects.bulk_create([
            DistributionPaymentRead(batch=batch,revision=batch.revision,kind=kind,author=author,
                                    payment=amounts[0],bonus=amounts[1])
            for (kind,author),amounts in totals.items()])
        revision = batch.revision
    PremiumDistribution.objects.filter(pk=batch.pk).update(prepared_revision=revision)
    instance.prepared_revision = revision


def adjust(facts, multipliers=None):
    if not facts:
        return []
    if multipliers is None:
        from .closing_coefficient import ReportMultipliers
        multipliers = ReportMultipliers(physical=True,mode='period-unified-v1')
    multipliers.load()
    changed = []
    for fact in facts:
        rate = multipliers.multiplier((fact.subdivision or '').casefold(),str(fact.year_key),
                                      fact.period,TAGS[fact.dataset.split('_')[-1]],fact.author)
        if fact.closing_factor == rate:
            continue
        values = {k:getattr(fact,k)*rate for k in MONEY}
        # Never round an override to make it fit the optional projection.
        if (rate != rate.quantize(Decimal('.0001')) or abs(rate) >= 10**8
                or any(v.adjusted()>=16 or v.as_tuple().exponent < -22 for v in values.values())):
            continue
        fact.closing_factor = rate
        for key,value in values.items():
            setattr(fact,'adjusted_'+key,value)
        changed.append(fact)
    return changed


def refresh_branch(record):
    if record.year != 2026:
        return
    from ..models import Subdivision
    branch = Subdivision.all_objects.values_list('subdivision_key',flat=True).get(pk=record.subdivision_id)
    rows = ShareholderPeriodRead.objects.select_for_update().filter(
        year_key=record.year,period=str(record.period),subdivision=branch,
        calculation__state='completed',calculation__is_archived=False).defer('explanation')
    changed = adjust(list(rows))
    if changed:
        ShareholderPeriodRead.objects.bulk_update(changed,['closing_factor',*('adjusted_'+k for k in MONEY)],batch_size=80)
