from pathlib import Path
from unittest.mock import MagicMock, patch
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from .services import individual_rules as rules
from .services import calculation_jobs as jobs


def definition():
    source=(Path(__file__).parent/'sql/review/sp_CalcBySub.refactored.sql').read_text()
    source=source[source.index('CREATE OR ALTER PROCEDURE'):].replace('@Year','@FactYear')
    source=source.replace("@PlanVersion nvarchar(255) = N'План продаж [Q1_2024] v4'", "@PlanVersion nvarchar(255),@QuarterShare decimal(9,8),@YearShare decimal(9,8),@PayoutThreshold decimal(9,8)")
    # The review fixture predates personal columns; keep its actual financial
    # gates and annotate the identity feature expected by the curator adapter.
    return source+'\n-- EmployeeCode: personal identity in the installed native procedure.\n'


def output_source(private):
    fact='tempdb..#share_fact' if private else 'DataWH.motivation.Fact'
    plan='tempdb..#share_plan_fact' if private else 'DataWH.motivation.PlanFact'
    return f"SELECT 1 INTO #fact; IF OBJECT_ID(N'{fact}') IS NOT NULL SELECT 1; SELECT 1 INTO #plan; IF OBJECT_ID(N'{plan}') IS NOT NULL SELECT 1; SELECT SUM(СуммаОтгрузокUSD) OVER(PARTITION BY Подразделение,Год,ТипКоэф) FROM #pf_base;"


class IndividualOutputTests(SimpleTestCase):
    def test_rule_storage_does_not_determine_output_table_names(self):
        for private in (False,True):
            for table in (rules.TABLE,rules.TEMP):
                for curator in (False,True):
                    with self.subTest(private=private,table=table,curator=curator):
                        source=output_source(private)
                        sql=rules.patch(source,table=table,curator=curator)
                        self.assertIn('FROM '+table+' r',sql)
                        self.assertEqual(sql.count('DELETE p FROM #fact'),1)
                        self.assertEqual(sql.count('DELETE p FROM #plan'),1)
                        self.assertEqual(rules.strip(sql),source)
                        self.assertEqual(rules.patch(sql,table=table,curator=curator),sql)
                        if curator:self.assertIn("THEN N'Кураторы'",sql)

    def test_numbered_plan_preserves_spelling_and_ignores_comments_and_literals(self):
        for private in (False, True):
            for table, curator in ((rules.TABLE, False), (rules.TEMP, True)):
                source = ("/* SELECT 1 INTO #plan */ SELECT N'INTO #plan_2001'; " +
                          output_source(private).replace('INTO #plan;', 'INTO #Plan_2024;'))
                sql = rules.patch(source, table=table, curator=curator)
                self.assertIn('DELETE p FROM #Plan_2024 p WHERE', sql)
                self.assertNotIn('DELETE p FROM #plan p', sql)
                self.assertEqual(rules.patch(sql, table=table, curator=curator), sql)
                self.assertEqual(rules.strip(sql), source)

    def test_missing_late_or_ambiguous_plan_is_rejected(self):
        source = output_source(True)
        for replacement in ('', 'SELECT 1 INTO #plan_other;',
                            'SELECT 1 INTO #plan; SELECT 1 INTO #plan_2024;'):
            with self.assertRaises(ValidationError):
                rules.patch(source.replace('SELECT 1 INTO #plan;', replacement) + ' SELECT 1 INTO #plan;')

    def test_missing_mixed_or_ambiguous_outputs_still_fail_closed(self):
        private=output_source(True)
        mixed=private.replace('tempdb..#share_plan_fact','DataWH.motivation.PlanFact')
        for source in ('SELECT 1',mixed,private+output_source(False),private+private,private+" IF OBJECT_ID('DataWH.motivation.Fact') IS NOT NULL SELECT 1;",private.replace('#share_fact','#swapped').replace('#share_plan_fact','#share_fact').replace('#swapped','#share_plan_fact')):
            with self.assertRaises(ValidationError):rules.patch(source)

    def test_comments_do_not_create_spurious_native_output_points(self):
        source="/* "+output_source(False)+" */\n"+output_source(True)
        sql=rules.patch(source,curator=True)
        self.assertIn('DELETE p FROM #fact',sql)
        self.assertEqual(rules.strip(sql),source)


@override_settings(MOTIVATION_MAIN_ALL_SUBDIVISIONS=False)
class CuratorPreparationTests(TestCase):
    def test_reference_procedure_prepares_curator_batch_using_persistent_rules(self):
        from .services import curator_sql
        cursor=MagicMock();cursor.fetchone.return_value=(definition(),None)
        cursor.fetchall.return_value=[('SubdivisionKey',),('SubdivisionName',)]
        with patch.object(jobs,'rules',return_value=[]),patch('admin_motivation.services.curators.enabled',return_value=True):
            jobs.prepare(cursor)
        sql=cursor.execute.call_args.args[0]
        self.assertIn(curator_sql.START,sql)
        self.assertIn('@PortalIndividualScopeMainCurator',sql)
        self.assertIn('FROM motivation.PortalIndividualRules r',sql)
        self.assertNotIn('FROM #share_individual_rules r',sql)
        self.assertIn("OBJECT_ID(N''tempdb..#share_fact'')",sql)

    def test_coefficient_export_prepares_curator_rules_and_commits_as_one_transaction(self):
        from django.db.models import QuerySet
        from .models import GlobalCoeffVersion
        from .test_individual_rules import rule
        from .services.sql_export import export_motivation
        version=GlobalCoeffVersion.objects.first()
        value=rule();value['kind']='Кураторы'
        QuerySet.update(GlobalCoeffVersion.objects.filter(pk=version.pk),status='approved',individual_rules=[value])
        connection=MagicMock();cursor=MagicMock()
        cursor.fetchone.return_value=(definition(),None)
        cursor.fetchall.return_value=[('SubdivisionKey',),('SubdivisionName',)]
        with patch.object(jobs,'rules',return_value=[]), \
             patch('admin_motivation.services.curators.enabled',return_value=True), \
             patch('admin_motivation.services.execution_tracking.record_export'):
            export_motivation(lambda *args:(connection,cursor))
        compiled=[call.args[0] for call in cursor.execute.call_args_list if 'CREATE PROCEDURE motivation.PortalCalcBySub' in call.args[0]]
        self.assertEqual(len(compiled),1)
        self.assertIn('@PortalIndividualScopeMainCurator',compiled[0])
        connection.commit.assert_called_once();connection.rollback.assert_not_called()
