from decimal import Decimal as D
from django.test import SimpleTestCase
from scripts.repair_purchase_quantity_precision import patched_definition,alter_statement


class QuantityPrecisionRepairTests(SimpleTestCase):
    def source(self):
        # Synthetic procedure skeleton only; no production definition/data.
        return '''CREATE PROCEDURE [dbo].[sp_CreateTableModel] AS
SELECT Date_,SUM(Количество) Количество INTO #stock_wo_rt FROM (
 SELECT Date_,Номенклатура,-Количество Количество,
 IIF(flag_order_in_purch=1,Количество,0) ПланПродаж,0 Сток,0 Приход,СценарийМодели
 FROM ModelPurch.dbo.PlanSalesERPModel
 UNION ALL
 SELECT ReportDate,Номенклатура,ВНаличии,0,ВНаличии,0,СценарийМодели FROM ModelPurch.dbo.StockModel
 UNION ALL
 SELECT ДатаПоступления,Номенклатура,i.ВНаличии,0,0,ВНаличии,СценарийМодели FROM ModelPurch.dbo.IncomesModel i
) t INNER JOIN ModelPurch.dbo.Goods g ON t.Номенклатура=g.PlanningKey;
SELECT N'-Количество Количество' label;'''

    def test_only_three_union_quantity_inputs_change(self):
        source=self.source()
        result,count=patched_definition(source)
        self.assertEqual(count,3)
        for expression in ('-Количество','ВНаличии','i.ВНаличии'):
            self.assertIn(f'CAST({expression} AS decimal(28,10))',result)
            result=result.replace(f'CAST({expression} AS decimal(28,10))',expression)
        self.assertEqual(result,source)

    def test_idempotent_and_alter_preserves_definition_body(self):
        updated,_=patched_definition(self.source())
        self.assertEqual(patched_definition(updated),(updated,0))
        altered=alter_statement(updated)
        self.assertTrue(altered.startswith('ALTER PROCEDURE [dbo]'))
        self.assertEqual(patched_definition(altered),(altered,0))
        self.assertEqual(alter_statement(updated.replace('CREATE PROCEDURE','CREATE OR ALTER PROCEDURE')),altered)

    def test_comments_and_brackets_do_not_change_matching_or_other_sql(self):
        source=self.source().replace('-Количество Количество','-/* note */[Количество] AS [Количество]').replace('SELECT ReportDate,','SELECT /* note */ ReportDate,')
        updated,count=patched_definition(source)
        self.assertEqual(count,3)
        self.assertIn('CAST(-/* note */[Количество] AS decimal(28,10))',updated)
        self.assertEqual(patched_definition(updated)[1],0)

    def test_unknown_partial_or_duplicate_blocks_fail_closed(self):
        source=self.source()
        cases=[source.replace('i.ВНаличии','other.ВНаличии'),source+'\n'+source,
               source.replace('-Количество Количество','CAST(-Количество AS decimal(28,10)) Количество')]
        for value in cases:
            with self.subTest(value=value[:30]),self.assertRaises(ValueError):patched_definition(value)
        with self.assertRaises(ValueError):alter_statement('CREATE PROCEDURE dbo.Other AS SELECT 1')

    def test_small_sale_rows_require_precision_before_sum(self):
        quantities=[D('.004')]*1982
        rounded_before_sum=sum((q.quantize(D('.01')) for q in quantities),D(0))
        preserved=sum((q.quantize(D('.0000000001')) for q in quantities),D(0))
        self.assertEqual(rounded_before_sum,0)
        self.assertEqual(preserved,D('7.928'))

    def test_check_mode_keeps_sql_unchanged_and_enables_requested_certificate_trust(self):
        self.run_command(apply=False)

    def test_apply_commits_only_after_definition_verification(self):
        self.run_command(apply=True)

    def test_definition_drift_rolls_back_without_altering(self):
        self.run_command(apply=True,drift=True)

    def run_command(self,*,apply,drift=False):
        import sys,tempfile
        from pathlib import Path
        from unittest.mock import MagicMock,patch
        from scripts import repair_purchase_quantity_precision as repair
        source=self.source();updated,_=patched_definition(source)
        connection=MagicMock();cursor=connection.cursor.return_value
        cursor.fetchone.side_effect=[('ModelPurch',source,True,True),(source+' drift',) if drift else (source,),(alter_statement(updated),)]
        module=MagicMock();module.connect.return_value=connection
        args=['repair','--trust-server-certificate']+(['--apply'] if apply else [])
        with tempfile.TemporaryDirectory() as folder,patch.object(repair,'ROOT',Path(folder)),patch.object(sys,'argv',args),patch.dict(sys.modules,{'pyodbc':module}),patch('builtins.print'):
            if drift:
                with self.assertRaises(ValueError):repair.main()
            else:repair.main()
            self.assertEqual(len(list(Path(folder).rglob('before.sql'))),1)
        self.assertIn('Encrypt=yes;TrustServerCertificate=yes',module.connect.call_args.args[0])
        if apply and not drift:
            connection.commit.assert_called_once()
            self.assertIn(alter_statement(updated),[c.args[0] for c in cursor.execute.call_args_list])
        else:
            connection.commit.assert_not_called()
            self.assertFalse(any(c.args[0].lstrip().startswith('ALTER PROCEDURE') for c in cursor.execute.call_args_list))
            connection.rollback.assert_called_once()
        connection.close.assert_called_once()
