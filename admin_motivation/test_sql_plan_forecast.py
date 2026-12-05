import sqlite3
from decimal import Decimal as D
from django.test import SimpleTestCase,TestCase
from django.http import QueryDict
from unittest.mock import patch
from .services.sql_plan_forecast import projection,prepare_history,VERSION
from .services.plan_premium_forecast import History,estimate,minimum_estimate,load,load_minimum
from . import test_plan_premium_forecast as fixtures


class SQLForecastParityTests(SimpleTestCase):
    def test_sql_matches_forecast_and_minimum_oracles_for_fallbacks_and_missing_inputs(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        plan=fixtures.plan
        dims=['Подразделение','АвторСделки','ГруппаПлановПродаж','ГруппаТоваров','Марка','Год','Квартал','ДатаЗакрытияСделки','СуммаПланUSD','VariationCalculate',*[f'K{i}' for i in range(5)],'TypeCoeff_']
        db.execute('CREATE TABLE input_plans('+','.join('['+d+']' for d in dims)+')')
        db.execute('CREATE TABLE saved_history(Подразделение,ГруппаПлановПродаж,ГруппаТоваров,Марка,Segment,USD)')
        db.execute('CREATE TABLE parameters(QuarterShare,YearShare)');db.execute('INSERT INTO parameters VALUES(.8,.2)')
        history=[fixtures.sale(usd=25),fixtures.sale(segment=2,usd=75),fixtures.sale(branch='ТЕРМОТРЕЙД',segment=4,usd=100)]
        from itertools import product
        source='SELECT 1 INTO #plan FROM source'
        for mode,fx,history_rows in product(('combined','separate'),(None,D('95.25')),(history,[])):
            db.execute('DELETE FROM saved_history')
            for r in history_rows:db.execute('INSERT INTO saved_history VALUES(?,?,?,?,?,?)',[r[k] for k in ['Подразделение','ГруппаПлановПродаж','ГруппаТоваров','Марка','Segment','USD']])
            oracle=History([{**r,'Подразделение':'Д-Москва' if mode=='combined' and r['Подразделение']=='ТЕРМОТРЕЙД' else r['Подразделение']} for r in history_rows])
            sql=projection(source,'Политики',mode,fx).replace('#share_forecast_history','saved_history').replace('#share_parameters','parameters').replace('#plan','input_plans').replace("N'","'")
            for row in [plan(),plan(Марка='Missing'),plan(Подразделение='New'),plan(Подразделение='Д-Москва'),plan(K2=None),plan(K4=None),plan(K0=-1),plan(СуммаПланUSD=0),plan(СуммаПланUSD=0,K2=None),plan(СуммаПланUSD=None),plan(СуммаПланUSD=-1000)]:
                db.execute('DELETE FROM input_plans')
                db.execute('INSERT INTO input_plans VALUES('+','.join('?' for _ in dims)+')',[row.get(k,'Политики' if k=='TypeCoeff_' else None) for k in dims])
                cur=db.execute(sql);actual=dict(zip([d[0] for d in cur.description],cur.fetchone()))
                self.assertEqual(actual['forecast_scope'],oracle.distribution(row)[1])
                for currency,rate in [('USD',D(1)),('RUB',fx)]:
                    expected=estimate(row,oracle,D('.8'),D('.2'),rate)
                    minimum=minimum_estimate(row,D('.8'),D('.2'),rate)
                    for prefix,values in [('Forecast',expected),('Minimum',minimum)]:
                        for part in ('quarter','annual'):
                            value=actual[prefix+part.title()+currency]
                            if values[part] is None:self.assertIsNone(value)
                            else:self.assertAlmostEqual(float(value),float(values[part]),places=7)

    def test_history_is_materialized_once_in_private_temp_table(self):
        sql=prepare_history()
        self.assertIn('INTO #share_forecast_history FROM sales',sql)
        self.assertNotIn('UPDATE DataWH',sql)


class SQLForecastReadTests(TestCase):
    setUp=fixtures.PlanForecastSnapshotTests.setUp

    def test_get_reads_ready_amounts_without_estimator_or_history(self):
        self.run.metadata={**self.run.metadata,'forecast_materialized_version':VERSION};self.run.save()
        chunk=self.run.chunks.get(dataset='forecast_plan_pol')
        chunk.payload=[{**r,'ForecastQuarterUSD':'20','ForecastAnnualUSD':'5','MinimumQuarterUSD':'8','MinimumAnnualUSD':'2','forecast_scope':'Товар'} for r in chunk.payload];chunk.save()
        with patch('admin_motivation.services.plan_premium_forecast.estimate',side_effect=AssertionError('GET must not calculate')),patch('admin_motivation.services.plan_premium_forecast.History',side_effect=AssertionError('GET must not load history')):
            rows=load(self.run,QueryDict('currency=USD'),['1'],['Политики'])
            self.assertEqual(rows[0]['quarter'],D(20))
            self.assertEqual(load_minimum(self.run,QueryDict('currency=USD'),['1'],['Политики'])[0]['quarter'],D(8))

    def test_old_snapshot_requires_new_calculation_instead_of_python_forecast(self):
        self.run.metadata.pop('forecast_materialized_version',None)
        with patch('admin_motivation.services.plan_premium_forecast.estimate',side_effect=AssertionError('No fallback')):
            self.assertEqual(load(self.run,QueryDict('currency=USD'),['1'],['Политики']),[])
