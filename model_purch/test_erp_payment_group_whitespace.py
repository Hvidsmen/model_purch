import importlib.util
from pathlib import Path
from django.test import SimpleTestCase

spec=importlib.util.spec_from_file_location('erp_whitespace_repair',Path(__file__).resolve().parents[1]/'scripts/repair_erp_payment_group_whitespace.py')
repair=importlib.util.module_from_spec(spec)
spec.loader.exec_module(repair)


class ErpPaymentWhitespaceTests(SimpleTestCase):
    def source(self):
        # Synthetic view: no production payment data or uploaded SQL definitions.
        return """CREATE VIEW [dbo].[vOrderPayERP] AS
SELECT p.PaymentDate, COALESCE(pg.GoodsKey,s.name) GoodsKey, SUM(p.USD) USD
FROM dbo.ExamplePayments p
LEFT JOIN dbo.ExampleItems n ON p.ItemID=n.ID
CROSS JOIN portal.Scenario s
LEFT JOIN ModelPurch.portal.vPGGoods_Lag pg
 ON pg.GoodsKey = CONCAT(COALESCE(n.Даичи_ГруппаПланирования,''),s.name )
WHERE p.Status LIKE '%Requested%' AND p.PaymentDate BETWEEN s.date_start_plan AND s.date_end_plan
GROUP BY p.PaymentDate,COALESCE(pg.GoodsKey,s.name)
"""

    def test_exact_match_then_unique_normalized_match_then_unallocated(self):
        source=self.source()
        patched,count=repair.patched_definition(source)
        self.assertEqual(count,3)
        self.assertEqual(patched.count(repair.FALLBACK),2)
        self.assertIn('WHERE pg.GoodsKey IS NULL',patched)
        self.assertIn('clean.scenario_name = s.name',patched)
        self.assertIn('HAVING COUNT_BIG(*) = 1',patched)
        self.assertIn(repair.normalized('n.Даичи_ГруппаПланирования'),patched)
        self.assertIn("NCHAR(160), N' '",patched)
        self.assertIn('NCHAR(9)',patched)
        self.assertIn('NCHAR(13)',patched)
        self.assertIn('NCHAR(10)',patched)
        # The payment amounts, time window, status and original exact join stay intact.
        restored=patched.replace(repair.APPLY,'').replace(repair.FALLBACK,'COALESCE(pg.GoodsKey,s.name)')
        self.assertEqual(restored,source)
        self.assertNotIn('TRANSLATE',patched)
        self.assertNotIn('UPDATE ',patched)

    def test_idempotent_and_alter_only_target_view(self):
        patched,_=repair.patched_definition(self.source())
        self.assertEqual(repair.patched_definition(patched),(patched,0))
        self.assertTrue(repair.alter(patched).startswith('ALTER VIEW [dbo].[vOrderPayERP]'))

    def test_partial_repair_rejected(self):
        patched,_=repair.patched_definition(self.source())
        with self.assertRaises(ValueError):repair.patched_definition(patched.replace(repair.FALLBACK,'s.name',1))

    def test_unknown_view_or_join_rejected(self):
        for source in (self.source().replace('vOrderPayERP','AnotherView'),
                       self.source().replace('LEFT JOIN ModelPurch.portal.vPGGoods_Lag','INNER JOIN ModelPurch.portal.vPGGoods_Lag'),
                       self.source().replace('s.name )','s.other_name )')):
            with self.subTest(source=source),self.assertRaises(ValueError):repair.patched_definition(source)

    def test_ambiguous_sql_and_alias_collision_rejected(self):
        for suffix in ('\nSELECT COALESCE(pg.GoodsKey,s.name)','\nSELECT pg_clean.GoodsKey'):
            with self.assertRaises(ValueError):repair.patched_definition(self.source()+suffix)

    def test_commented_examples_are_not_modified(self):
        source='-- COALESCE(pg.GoodsKey,s.name)\n'+self.source()
        patched,_=repair.patched_definition(source)
        self.assertTrue(patched.startswith('-- COALESCE(pg.GoodsKey,s.name)\n'))
