import re
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import Mock
from django.test import TestCase,SimpleTestCase
from django.db.models import QuerySet
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.conf import settings
from base.testing import authorize_admin
from .models import GlobalCoeffVersion
from .services import version_thresholds as thresholds
from .services.versions import create_version


class VersionThresholdTests(TestCase):
    def setUp(self):
        self.user=authorize_admin(self.client)
        self.version=GlobalCoeffVersion.objects.order_by('pk').first() or GlobalCoeffVersion.objects.create(effective_from=date(2001,1,1))

    def test_global_ui_save_copy_validation_and_approved_immutability(self):
        self.assertContains(self.client.get(reverse('global_coeff_admin_motivation'),{'version':self.version.pk}),'Порог выполнения плана для выплаты')
        response=self.client.post(reverse('motivation_version_payout_threshold'),{
            'version':self.version.pk,'revision':self.version.revision,'threshold_percent':'90'})
        self.assertEqual(response.status_code,302)
        self.version.refresh_from_db();self.assertEqual(self.version.payout_threshold,D('.9'))
        with self.assertRaises(ValidationError):
            self.version.payout_threshold=D('1.01');self.version.save()
        self.version.refresh_from_db()
        copied=create_version(date(2027,1,1),source_version=self.version.pk)
        self.assertEqual(copied.payout_threshold,D('.9'))
        QuerySet.update(GlobalCoeffVersion.objects.filter(pk=copied.pk),status='approved')
        copied.refresh_from_db();copied.payout_threshold=D('.7')
        with self.assertRaises(ValidationError):copied.save()

    def test_stale_save_and_range_errors_do_not_change_version(self):
        url=reverse('motivation_version_payout_threshold')
        for value in ('-1','101','NaN','Infinity','abc'):
            response=self.client.post(url,{'version':self.version.pk,'revision':self.version.revision,'threshold_percent':value})
            self.assertEqual(response.status_code,302)
            self.version.refresh_from_db();self.assertEqual(self.version.payout_threshold,D('.8'))
        self.client.post(url,{'version':self.version.pk,'revision':'999','threshold_percent':'50'})
        self.version.refresh_from_db();self.assertEqual(self.version.payout_threshold,D('.8'))

    def test_approved_export_and_frozen_threshold_timeline(self):
        self.version.payout_threshold=D('.75');self.version.save()
        QuerySet.update(GlobalCoeffVersion.objects.filter(pk=self.version.pk),status='approved')
        rows=thresholds.timeline()
        self.assertEqual(thresholds.for_date(rows,date(2027,6,30)),D('.75'))
        newer=create_version(date(2027,7,1),source_version=self.version.pk)
        newer.payout_threshold=D('.9');newer.save()
        QuerySet.update(GlobalCoeffVersion.objects.filter(pk=newer.pk),status='approved')
        current=thresholds.timeline()
        self.assertEqual(thresholds.for_date(current,date(2027,6,30)),D('.75'))
        self.assertEqual(thresholds.for_date(current,date(2027,7,1)),D('.9'))
        self.assertEqual(thresholds.for_date(rows,date(2027,12,31)),D('.75'))
        cursor=Mock();thresholds.export(cursor,[self.version,newer])
        self.assertEqual(len(cursor.executemany.call_args.args[1]),2)
        thresholds.prepare_shareholder(cursor,rows)
        self.assertIn('#share_payout_thresholds',cursor.executemany.call_args.args[0])

    def test_compiled_shareholder_year_guard_uses_one_frozen_year_threshold(self):
        from .test_shareholder_original_rules import OriginalSQLTests
        from .services.shareholder_sql import private_sql
        native=OriginalSQLTests.compiled(self,'all_2026')
        self.assertIn(thresholds.TABLE,native)
        adapted=private_sql(native,'combined','threshold-check',original_rules=True,regional_policy=True)
        self.assertNotIn(thresholds.TABLE,adapted)
        private=thresholds.patch(adapted,table='#share_payout_thresholds',required=True)
        year=private[:private.index(' AS YearEligible INTO #share_eligibility')]
        year=year[year.rfind('SELECT DISTINCT [Подразделение]'):]
        self.assertIn(thresholds.date_expression(5),year)
        self.assertNotIn(thresholds.date_expression(2),year)
        self.assertNotIn(thresholds.date_expression(3),year)

    def test_prepare_with_enabled_curators_and_commented_period_aliases(self):
        from unittest.mock import MagicMock,patch
        from .services import calculation_jobs
        from .services.shareholder_sql import private_sql
        source=(Path(settings.BASE_DIR)/'admin_motivation/sql/review/sp_CalcBySub.refactored.sql').read_text()
        source=source[source.index('CREATE OR ALTER PROCEDURE'):].replace('@Year','@FactYear')
        source=source.replace("@PlanVersion nvarchar(255) = N'План продаж [Q1_2024] v4'","@PlanVersion nvarchar(255),@QuarterShare decimal(9,8),@YearShare decimal(9,8),@PayoutThreshold decimal(9,8)")
        # The older review fixture has no personal employee column yet.
        source+='\n-- EmployeeCode: enable the curator adapter for this parser regression.\n'
        def adapted(*args,**kwargs):
            value=private_sql(*args,**kwargs)
            import re
            return re.sub(r"('(?:[1-4] Квартал[^']*|Год)')\s+КварталМотивации",r"\1 /* native period alias */ AS [КварталМотивации]",value)
        for variant in ('main','all_2026','separate_2026'):
            cursor=MagicMock();cursor.fetchone.return_value=(source,None);cursor.fetchall.return_value=[('SubdivisionKey',),('SubdivisionName',)]
            with patch.object(calculation_jobs,'rules',return_value=[]),patch('admin_motivation.services.curators.enabled',return_value=True),patch('admin_motivation.services.curator_sql.private_sql',side_effect=adapted):
                calculation_jobs.prepare(cursor,variant)
            compiled=cursor.execute.call_args.args[0]
            self.assertIn('-- Portal curator calculations begin.',compiled)
            self.assertIn('PortalPayoutThresholds',compiled)


class VersionThresholdSQLTests(SimpleTestCase):
    def test_native_payout_guards_get_dated_lookup_but_monetary_shares_stay(self):
        from .services.payout_threshold import parameterize
        source=(Path(settings.BASE_DIR)/'admin_motivation/sql/review/sp_CalcBySub.refactored.sql').read_text()
        source=parameterize(source)
        result=thresholds.patch(source,required=True)
        self.assertIn('vt.Date_<=EOMONTH(DATEFROMPARTS([Год]',result)
        self.assertIn('motivation.PortalPayoutThresholds',result)
        self.assertEqual(result.count('*0.8'),source.count('*0.8'))
        self.assertEqual(thresholds.patch(result),result)
        self.assertEqual(thresholds.unpatch(result),source)
        self.assertIn(thresholds.date_expression(2),result)
        self.assertIn(thresholds.date_expression(3),result)
        self.assertIn(thresholds.date_expression(5),result)
        self.assertNotIn('[Квартал]*3',result)
        frozen=result.replace(thresholds.TABLE,'#share_payout_thresholds')
        self.assertNotIn(thresholds.TABLE,frozen)
        self.assertIn('#share_payout_thresholds',frozen)

    def test_unsupported_threshold_source_fails_closed(self):
        with self.assertRaises(ValidationError):thresholds.patch('SELECT 1',required=True)

    def test_lookup_changes_eligibility_by_version_date_and_uses_frozen_table(self):
        import sqlite3,calendar
        db=sqlite3.connect(':memory:')
        db.create_function('DATEFROMPARTS',3,lambda y,m,d:date(y,m,d).isoformat())
        db.create_function('EOMONTH',1,lambda value:date.fromisoformat(value).replace(day=calendar.monthrange(int(value[:4]),int(value[5:7]))[1]).isoformat())
        db.executescript('CREATE TABLE thresholds(Date_ text,Threshold_ real); CREATE TABLE frozen(Date_ text,Threshold_ real); CREATE TABLE periods([Год] int,[Квартал] int); INSERT INTO thresholds VALUES ("2001-01-01",.75),("2027-07-01",.9); INSERT INTO frozen VALUES ("2001-01-01",.75); INSERT INTO periods VALUES (2027,2),(2027,3);')
        def values(table):
            expr=thresholds.lookup(table).replace('SELECT TOP (1)','SELECT').replace('ORDER BY vt.Date_ DESC)','ORDER BY vt.Date_ DESC LIMIT 1)')
            return list(db.execute('SELECT '+expr+', CASE WHEN .85<'+expr+' THEN 0 ELSE 1 END FROM periods',{'PayoutThreshold':.8}))
        self.assertEqual(values('thresholds'),[(.75,1),(.9,0)])
        self.assertEqual(values('frozen'),[(.75,1),(.75,1)])
        db.close()

    def test_period_alias_variants_and_structural_quarter_are_supported(self):
        examples=[("SELECT ' 2 Квартал' /* note */ AS [КварталМотивации]",2),
            ("SELECT [КварталМотивации]=N'Год'",5),
            ("SELECT IIF(p.[Квартал]=3,Amount,0) Amount",3),
            ("SELECT IIF([Квартал]=4,Amount,0) Amount",4)]
        for source,expected in examples:
            with self.subTest(source=source):self.assertEqual(thresholds.projection_period(source),expected)
        self.assertIsNone(thresholds.projection_period('SELECT IIF(Квартал=2,Amount,0),IIF(Квартал=3,Amount,0)'))

    def test_nested_union_does_not_hide_outer_period_label(self):
        source="""SELECT [Год],
 (SELECT SUM(v) FROM (SELECT 1 v UNION ALL SELECT 2 v) q) Extra,
 IIF(SUM(Fact_) OVER(PARTITION BY [Год])/SUM(Plan_) OVER(PARTITION BY [Год])<@PayoutThreshold,0,Amount_) Pay,
 N'Год' AS [КварталМотивации] FROM #pf_base
 UNION ALL
 SELECT [Год],0,0,N'2 Квартал' AS [КварталМотивации] FROM #pf_base;"""
        result=thresholds.patch(source,required=True)
        self.assertIn(thresholds.date_expression(5),result)
        self.assertNotIn(thresholds.date_expression(2),result)
        self.assertEqual(thresholds.unpatch(result),source)

    def test_projection_stops_at_next_statement_without_semicolon(self):
        source="""SELECT [Год],
 IIF(SUM(Fact_) OVER(PARTITION BY [Год])/SUM(Plan_) OVER(PARTITION BY [Год])<@PayoutThreshold,0,IIF(Квартал=2,Amount_,0)) Pay,
 N'2 Квартал' AS [КварталМотивации] FROM #pf_base
 SELECT [Год], N'Год' AS [КварталМотивации] FROM #pf_base;"""
        result=thresholds.patch(source,required=True)
        self.assertIn(thresholds.date_expression(2),result)
        self.assertNotIn(thresholds.date_expression(5),result)

    def test_derived_payout_guards_use_outer_payout_period(self):
        # Artificial SQL: reproduce the nesting contract without publishing
        # the supplied procedure, its schema or business expressions.
        blocks=[]
        for period in (2,3,4,5,5):
            label=f'{period} Квартал' if period<5 else 'Год'
            guard='SUM(actual) OVER() / SUM(target) OVER() < @PayoutThreshold'
            blocks.append(f"""SELECT [Год], [Квартал], '{label}' КварталМотивации,
                IIF(payout_scope.BelowThreshold=1,0,amount) paid
                FROM (SELECT *, IIF({guard} OR {guard} OR {guard},1,0) AS BelowThreshold
                      FROM sample_data WHERE [Квартал] IN (1,2,3,4)) AS payout_scope""")
        source='\nUNION ALL\n'.join(blocks)
        result=thresholds.patch(source,required=True)
        before=source.split('UNION ALL')
        after=result.split('UNION ALL')
        self.assertEqual(len(after),5)
        for original,patched,period in zip(before,after,(2,3,4,5,5)):
            count=len(re.findall(r'<\s*@PayoutThreshold',original))
            self.assertEqual(count,3)
            self.assertEqual(patched.count(thresholds.lookup(period=period)),count)
        self.assertEqual(thresholds.unpatch(result),source)
        self.assertEqual(thresholds.patch(result),result)
        frozen=thresholds.patch(source,table='#share_payout_thresholds',required=True)
        self.assertNotIn(thresholds.TABLE,frozen)
        self.assertEqual(frozen.count('#share_payout_thresholds'),15)

    def test_unrelated_inner_threshold_cannot_inherit_outer_period(self):
        source="SELECT '2 Квартал' КварталМотивации FROM (SELECT IIF(x < @PayoutThreshold,0,1) value FROM t) unrelated"
        with self.assertRaises(ValidationError):thresholds.patch(source,required=True)
