from decimal import Decimal as D
from itertools import product
import sqlite3
from django.test import SimpleTestCase,TestCase
from .services.plan_execution import inputs,execution,patch,sql_ratio
from . import test_shareholder_original_rules as fixtures
from .services.shareholder_sql import private_sql
from .services.zero_premium_reasons import Reasons
from .test_zero_premium_reasons import run,source,base


class ExecutionTests(SimpleTestCase):
    def test_missing_plan_is_actual_and_absent_fact_is_zero(self):
        for plan,fact,expected in [(None,100,1),(0,100,1),(100,None,0),(None,None,0),(0,0,0),(100,0,0),(100,75,D('.75')),(100,-10,D('-.1'))]:
            with self.subTest(plan=plan,fact=fact):self.assertEqual(execution(plan,fact),expected)
        self.assertEqual(inputs(None,100),(D(100),D(100)))

    def test_native_and_regional_sql_ratios_match_python_without_one_dollar_plan(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.execute('CREATE TABLE inputs(СуммаПланUSD REAL,СуммаОтгрузокUSD REAL,Branch TEXT)')
        for expr in ('SUM(СуммаОтгрузокUSD)/SUM(IIF(СуммаПланUSD=0,1,СуммаПланUSD))',
                     'COALESCE(SUM(СуммаОтгрузокUSD)/NULLIF(SUM(СуммаПланUSD),0),0)',
                     'SUM(СуммаОтгрузокUSD) OVER(PARTITION BY Branch)/SUM(IIF(СуммаПланUSD=0,1,СуммаПланUSD)) OVER(PARTITION BY Branch)'):
            sql=patch('SELECT '+expr+' AS Execution FROM inputs')
            self.assertNotIn('IIF(',sql)
            for plan,fact in product((None,0,100),(None,0,75,125)):
                db.execute('DELETE FROM inputs');db.execute('INSERT INTO inputs VALUES(?,?,?)',(plan,fact,'A'))
                value=db.execute(sql).fetchone()[0]
                self.assertAlmostEqual(value,float(execution(plan,fact)))
        # A real target is kept for a mixed group: fall back only when the
        # target of the complete execution window is missing.
        db.execute('DELETE FROM inputs');db.executemany('INSERT INTO inputs VALUES(?,?,?)',[(100,60,'A'),(0,40,'A')])
        sql=patch('SELECT SUM(СуммаОтгрузокUSD)/SUM(IIF(СуммаПланUSD=0,1,СуммаПланUSD)) FROM inputs')
        self.assertEqual(db.execute(sql).fetchone()[0],1)

    def test_missing_formula_plan_does_not_create_false_failed_condition(self):
        rows=[source(1,90),source(2,90)]
        rows[1]['СуммаПланUSD']=0
        rows[1]['СуммаОтгрузокUSD']=90
        check=Reasons(run(),'Политики',rows,[rows[1]],[base(70)],[base(90)])
        check.get('Д-Питер','Иванов',2026,'2',D(0))
        failures=check.failures_for('Д-Питер','Иванов',2026,'2')
        self.assertTrue(failures)
        self.assertFalse(any('формуле' in f['label'] for f in failures))
        self.assertTrue(any(f['label']=='План подразделения' for f in failures))

    def test_absent_fact_is_zero_and_not_an_unknown_remaining_amount(self):
        from django.template.loader import render_to_string
        rows=[source(1,0),source(2,0)]
        rows[1]['СуммаПланUSD']=0
        rows[1]['СуммаОтгрузокUSD']=0
        check=Reasons(run(),'Политики',rows,[rows[1]],[base(90)],[base(90)])
        check.get('Д-Питер','Иванов',2026,'2',D(0))
        failures=check.failures_for('Д-Питер','Иванов',2026,'2')
        formula=next(f for f in failures if 'формуле' in f['label'])
        self.assertTrue(formula['no_fact'])
        html=render_to_string('admin_motivation/reports_next/_personal_failed_conditions.html',{'personal_failed_conditions':[formula]})
        self.assertIn('выполнение — 0%',html)
        self.assertNotIn('остаток нельзя определить',html)



class CompiledExecutionTests(TestCase):
    compiled=fixtures.OriginalSQLTests.compiled

    def test_rule_is_explicit_and_runs_before_frozen_year_eligibility(self):
        for variant,mode in [('all_2026','combined'),('separate_2026','separate')]:
            definition=self.compiled(variant)
            for regional in (False,True):
                sql=private_sql(definition,mode,'new',original_rules=True,regional_policy=regional,missing_plan_actual=True)
                self.assertIn('THEN 0.0 WHEN COALESCE(',sql)
                self.assertIn('INTO #share_eligibility',sql)
                # Standalone plan projections are preserved; only execution
                # denominators are normalized and protected.
                self.assertNotRegex(sql, r'\)\s*/\s*IIF\s*\(VariationCalculate')
                self.assertNotRegex(sql, r'\)\s*/\s*SUM\s*\(\s*IIF\s*\(\s*СуммаПланUSD')
                self.assertNotIn('UPDATE DataWH',sql)


class FrozenExecutionTests(TestCase):
    setUp=fixtures.OriginalSnapshotTests.setUp

    def test_existing_payout_stays_frozen_and_report_requests_new_calculation(self):
        from django.http import QueryDict
        from .services import shareholder_reports
        from .services.plan_execution import VERSION
        chunk=self.run.chunks.get(dataset='report_pol')
        for row in chunk.payload:
            if str(row['КварталМотивации']).startswith('2'):
                row['СуммаПланUSD']='0';row['СуммаОтгрузокUSD']='100'
        chunk.save()
        query=QueryDict('period=2&type=Политики&currency=USD')
        old=shareholder_reports.data_for(self.run,query)
        self.assertTrue(old['missing_plan_requires_recalculation'])
        self.assertEqual(old['total'],D(200))
        self.run.metadata['missing_plan_policy']=VERSION
        updated=shareholder_reports.data_for(self.run,query)
        self.assertFalse(updated['missing_plan_requires_recalculation'])
        self.assertEqual(old['rows'],updated['rows'])


class SelectedScopeExecutionTests(SimpleTestCase):
    def test_selected_scopes_and_forecast_match_policy(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        for suffix in ('', 'КварталFC'):
            fact = 'СуммаОтгрузокUSD' + suffix
            plan = 'СуммаПланUSD' + suffix
            db.execute(f'CREATE TABLE input{len(suffix)}({plan} REAL,{fact} REAL,Branch TEXT,Author TEXT,VariationCalculate TEXT)')
            global_window = ' OVER(PARTITION BY Branch)'
            personal_window = ' OVER(PARTITION BY Branch,Author)'
            condition = "VariationCalculate='global'"
            numerator = f'IIF({condition},SUM({fact}){global_window},SUM({fact}){personal_window})'
            denominator = f'IIF({condition},NULLIF((NULLIF((SUM({plan}){global_window}),0)),0),SUM(IIF({plan}=0,1,{plan})){personal_window})'
            # Include a plain ratio: previously it made patch() succeed while
            # leaving the selected-scope ratio unprotected.
            sql = patch(f'SELECT SUM({fact}){personal_window}/SUM({plan}){personal_window}, {numerator}/{denominator} FROM input{len(suffix)}')
            for mode, target, actual in product(('global', 'personal'), (None, 0, 100), (None, 0, 75, -10)):
                with self.subTest(suffix=suffix, mode=mode, target=target, actual=actual):
                    db.execute(f'DELETE FROM input{len(suffix)}')
                    db.execute(f'INSERT INTO input{len(suffix)} VALUES(?,?,?,?,?)', (target, actual, 'A', 'one', mode))
                    result = db.execute(sql).fetchone()
                    self.assertAlmostEqual(result[1], float(execution(target, actual)))
            db.execute(f'DELETE FROM input{len(suffix)}')
            db.executemany(f'INSERT INTO input{len(suffix)} VALUES(?,?,?,?,?)', [(100,60,'A','one','global'),(0,20,'A','two','personal')])
            result = db.execute(sql).fetchall()
            self.assertEqual([row[1] for row in result], [.8,1])

    def test_nested_window_and_unrelated_plan_projection_are_preserved(self):
        projection = 'SUM(IIF(СуммаПланUSD=0,1,СуммаПланUSD)) AS LegacyPlan'
        window = ' OVER(PARTITION BY IIF(Branch=1,2,3))'
        numerator = 'SUM(t.[СуммаОтгрузокUSD])' + window
        denominator = 'SUM(IIF(t.[СуммаПланUSD]=0,1,t.[СуммаПланUSD]))' + window
        untouched = "-- SUM(СуммаОтгрузокUSD)/SUM(СуммаПланUSD)\nSELECT 'SUM(СуммаОтгрузокUSD)/SUM(СуммаПланUSD)', Amount/SUM(Amount), "
        result = patch(untouched + projection + ', (' + numerator + ')/(' + denominator + ')')
        self.assertIn(untouched + projection, result)
        self.assertIn('SUM(t.[СуммаПланUSD])' + window, result)
        self.assertIn('THEN 1.0', result)

    def test_unsupported_selectors_fail_closed(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            patch('SELECT IIF(flag=1,SUM(СуммаОтгрузокUSD),Other)/SUM(СуммаПланUSD)')
