from decimal import Decimal as D
from django.test import SimpleTestCase,TestCase
from .services.today_average_rates import tables,group
from . import test_shareholders as fixtures


def row(planning,weights,values,period='1 Квартал'):
    result={'ГруппаПлановПродаж':planning,'КварталМотивации':period}
    for i,(w,k) in enumerate(zip(weights,values)):
        result[f'K{i}Weight']=D(str(w))
        result[f'K{i}WeightedSum']=D(str(w))*D(str(k))
    return result


def ledger(rows,kind='Политики'):
    return {'sections':[{'kind':kind,'data':{'_source_rows':rows}}]}


class WeightedRateTests(SimpleTestCase):
    def test_separate_segment_weights_zero_rate_and_all_four_groups(self):
        data=ledger([row('1. RAC',[100,300,0,100,100],[.01,.02,0,0,.03]),
                     row('1. RAC ACC',[300,100,0,100,0],[.03,.04,0,0,.99]),
                     row('2. VRF',[1]*5,[.1]*5),row('3. PROF',[1]*5,[.2]*5),row('9. OTHER',[1]*5,[.3]*5)])
        result=tables(data)[0]['rows']
        self.assertEqual([r['label'] for r in result],['RAC','VRF','PROF','Остальное'])
        self.assertEqual(result[0]['values'],[D('.025'),D('.025'),None,D(0),D('.03')])
        self.assertEqual(result[1]['values'],[D('.1')]*5)

    def test_periods_and_kinds_are_never_mixed_and_returns_remain_signed(self):
        data=ledger([row('1. RAC',[100]*5,[.01]*5),row('1. RAC',[-20]*5,[.02]*5),
                     row('1. RAC',[100]*5,[.9]*5,'Год')])
        data['sections']+=ledger([row('1. RAC',[100]*5,[.5]*5)],'Директора')['sections']
        result=tables(data)
        self.assertEqual(result[0]['rows'][0]['values'],[D('.0075')]*5)
        self.assertEqual(result[1]['rows'][0]['values'],[D('.9')]*5)
        self.assertEqual(result[2]['rows'][0]['values'],[D('.5')]*5)
        for label in ('4. VENT','',None,'RACCOON'):
            self.assertEqual(group(label),'Остальное')


class TodayRateReportTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp
    url=fixtures.SnapshotTests.url

    def test_initial_screen_uses_selected_saved_rows_without_full_matrix(self):
        chunk=self.run.chunks.get(dataset='report_pol')
        chunk.payload += [{**r,'АвторСделки':'Другой','K0WeightedSum':'99999'} for r in chunk.payload]
        chunk.save()
        response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','period':'1'})
        self.assertEqual(response.status_code,200)
        self.assertFalse(response.context['today_full'])
        result=response.context['today_average_rates']
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['rows'][0]['values'],[D('.015')]*5)
        self.assertContains(response,'data-today-average-rates')
        self.assertContains(response,'Остальное')
        self.assertContains(response,'С весом по обороту ОЗС')
