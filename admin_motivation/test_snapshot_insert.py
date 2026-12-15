import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase

from .services import report_read_models as reads, snapshot_insert as bulk
from .services import shareholder_runner as runner
from . import test_shareholders as fixtures


class SnapshotBatchTests(SimpleTestCase):
    def setUp(self):
        bulk.statement.cache_clear()
        self.addCleanup(bulk.statement.cache_clear)

    def capture(self, dataset, payload, enriched=False):
        chunk = SimpleNamespace(pk=51, dataset=dataset, payload=payload)
        with patch.object(bulk, 'connection') as db, patch.object(bulk.transaction, 'atomic'):
            db.vendor = 'microsoft'
            db.ops.quote_name.side_effect = lambda name: '[' + name + ']'
            cursor = db.cursor.return_value.__enter__.return_value
            cursor.nextset.return_value = None
            reads.write(chunk, enriched=enriched, run=SimpleNamespace(_snapshot_openjson=True))
            cursor.execute.assert_called_once()
            sql, params = cursor.execute.call_args.args
            self.assertEqual(sql.count('%s'), len(params))
            self.assertEqual(params[-2:], [51, len(payload)])
            self.assertIn('IF @@ROWCOUNT <>', sql)
            self.assertIn('j.[key]', sql)
            names = bulk.statement(reads.model_for(dataset), enriched)[1]
            return sql, params, [dict(zip(names, row)) for row in json.loads(params[-3])]

    def test_one_insert_per_500_rows_without_retransmitting_the_archive(self):
        payload = [{'АвторСделки':"О'Брайен", 'ДатаЗакрытияСделки':'2026-03-31',
                    'СуммаОтгрузокUSD':'1E-18', 'extra':'archive-only'} for _ in range(500)]
        sql, params, rows = self.capture('deals_pol', payload)
        self.assertIn('OPENJSON(s.[payload])', sql)
        self.assertNotIn('archive-only', params[0])
        self.assertNotIn("О'Брайен", sql)
        self.assertEqual(rows[499]['author'], "О'Брайен")
        self.assertEqual(rows[499]['position'], 499)
        self.assertEqual(rows[0]['closed_date'], '2026-03-31')
        self.assertEqual(rows[0]['shipments'], '0.000000000000000001')
        self.assertIsNone(rows[0]['quarterly'])

    def test_enriched_premiums_keep_derived_values_separate(self):
        payload = [{'КварталМотивации':'Год','_shareholder_original_rules':True,
                    'СуммаМотивацииRURУчетПроцента':'123.45', 'extra':'x'*5100}]
        sql, params, rows = self.capture('report_pol', payload, True)
        self.assertNotIn('OPENJSON(s.[payload])', sql)
        self.assertEqual(json.loads(params[0]), payload)
        self.assertEqual(rows[0]['period'], '5')
        self.assertEqual(rows[0]['paid_rub'], '123.45')

    def test_all_projection_schemas(self):
        for dataset in ('annual_dir','eligibility_pol','forecast_plan_sales','partners_cur','execution_pol'):
            with self.subTest(dataset=dataset):
                sql, _, rows = self.capture(dataset, [{'ScopeAuthor':'Куратор'}])
                self.assertIn(reads.model_for(dataset)._meta.db_table, sql)
                self.assertEqual(rows[0]['author'], 'Куратор')

    def test_compatibility_is_probed_once_per_run(self):
        with patch.object(bulk, 'connection') as db:
            db.vendor = 'microsoft'
            cursor = db.cursor.return_value.__enter__.return_value
            cursor.fetchone.side_effect = [(120,), (150,)]
            run = SimpleNamespace()
            self.assertFalse(bulk.supported(run))
            self.assertFalse(bulk.supported(run))
            self.assertTrue(bulk.supported(SimpleNamespace()))
            self.assertEqual(cursor.execute.call_count, 2)


class SnapshotProgressTests(TestCase):
    setUp = fixtures.SnapshotTests.setUp

    def test_running_job_reports_committed_rows(self):
        self.run.state = 'running'
        self.run.save(update_fields=['state'])
        cursor = Mock(description=[('АвторСделки',)])
        cursor.fetchmany.side_effect = [[('Тест',)], [('Тест',)], []]
        with patch.object(runner, 'monotonic', side_effect=[0, 1, 15, 16]):
            runner.save_query(self.run, cursor, 'combined', 'partners_pol', 'SELECT fixture')
        self.run.refresh_from_db()
        self.assertIn('Партнёры · Политики', self.run.stage)
        self.assertIn('сохранено строк: 2', self.run.stage)
