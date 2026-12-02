from datetime import date
from unittest.mock import Mock
from django.test import TestCase,SimpleTestCase
from . import test_shareholders as fixtures
from . import test_shareholder_original_rules as originals
from .services import shareholder_runner as runner
from .services.shareholder_sql import private_sql,ORIGINAL_AUTHORS_SQL
from .shareholder_forms import CalculationForm
from .main_job_forms import MainJobForm


class OriginalAuthorRunsTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp

    def test_new_runs_always_disable_threshold_even_from_old_forms(self):
        run=runner.create({'source_job':self.job,'name':'Original authors','as_of':date(2026,12,1),
            'quarters':[1,2,3,4],'scenario':'combined','threshold_percent':99},self.user)
        self.assertEqual(run.threshold_percent,0)
        self.assertEqual(run.configuration['author_allocation'],'original-v1')
        self.run.refresh_from_db()
        self.assertNotIn('author_allocation',self.run.configuration)
        self.assertEqual(self.run.threshold_percent,1)
        self.assertNotIn('threshold_percent',CalculationForm().fields)
        self.assertNotIn('threshold_percent',MainJobForm().fields)

    def test_original_mode_never_aggregates_or_allocates_authors(self):
        self.run.configuration['author_allocation']='original-v1'
        cursor=Mock();cursor.fetchone.return_value=(0,)
        cursor.fetchall.side_effect=AssertionError('No turnover redistribution query')
        self.assertEqual(runner.prepare_mapping(cursor,self.run),[])
        cursor.executemany.assert_not_called()
        self.assertEqual(cursor.execute.call_count,2)
        self.assertIn('CREATE TABLE #share_author_map',cursor.execute.call_args.args[0])

    def test_legacy_runs_keep_their_frozen_allocation(self):
        cursor=Mock();cursor.fetchone.return_value=(0,)
        cursor.fetchall.return_value=[('Д-Москва','Большой',999),('Д-Москва','Малый',1)]
        weights=runner.prepare_mapping(cursor,self.run)
        self.assertEqual([w['assigned'] for w in weights if w['original']=='Малый'],['Большой'])
        cursor.executemany.assert_called_once()


class OriginalAuthorSQLTests(TestCase):
    def test_new_fact_copies_original_columns_without_any_recipient_join(self):
        definition=fixtures.SQLTests().definition()
        sql=private_sql(definition,'combined','new',original_authors=True)
        self.assertIn(ORIGINAL_AUTHORS_SQL,sql)
        self.assertIn('SELECT s.*,s.[Даичи_АвторСделкиНаименование] AS ShareOriginalAuthor',sql)
        self.assertNotIn('COALESCE(m.AssignedAuthor',sql)
        self.assertNotIn('SUM(other.Weight_)',sql)
        self.assertIn('CAST(1 AS decimal(38,24)) AS ShareWeight',sql)
        # No amounts, names or NULLs are rewritten on this copy path.
        self.assertNotIn('Price',ORIGINAL_AUTHORS_SQL)
        self.assertNotIn('LTRIM',ORIGINAL_AUTHORS_SQL)
        legacy=private_sql(definition,'combined','old')
        self.assertIn('COALESCE(m.AssignedAuthor',legacy)

    def test_regional_plan_shares_do_not_reassign_returns_or_unknown_authors(self):
        definition=originals.OriginalSQLTests().compiled('all_2026')
        sql=private_sql(definition,'combined','new',original_rules=True,regional_policy=True,original_authors=True)
        self.assertIn(ORIGINAL_AUTHORS_SQL,sql)
        self.assertIn("DELETE FROM #share_region_turnover WHERE Turnover_<=0 OR NULLIF(Author_,N'') IS NULL;",sql)
        self.assertNotIn("THROW 50082,N'Нет положительного факта автора после перераспределения",sql)
        self.assertNotIn('COALESCE(m.AssignedAuthor',sql)
        self.assertIn('THROW 50084',sql) # Conservation of the allocated policy plan stays checked.


    def test_passthrough_sql_keeps_small_negative_zero_and_null_authors(self):
        import sqlite3
        db=sqlite3.connect(':memory:')
        try:
            db.execute('CREATE TABLE Subdivisions(SubdivisionKey text,SubdivisionName text)')
            db.execute("INSERT INTO Subdivisions VALUES ('M','Д-Москва')")
            db.execute('CREATE TABLE prepared(Subdivision text,[Даичи_АвторСделкиНаименование] text,Price numeric,PriceRUR numeric,AmountUSDIt_ITW numeric,BallsOuterUSD numeric,AmountExwAEUSD numeric)')
            original=[('M','Основной',1000,90000,10,2,500),('M','Меньше 1%',1,90,0,0,1),
                ('M','Возврат',-5,-450,0,0,-2),('M','Нулевой',0,0,0,0,0),
                ('M',None,4,360,0,0,1),('M','  Автор с пробелами  ',3,270,0,0,1)]
            db.executemany('INSERT INTO prepared VALUES (?,?,?,?,?,?,?)',original)
            # Adapt SELECT INTO and local table names only; execute its actual projection/join.
            sql=ORIGINAL_AUTHORS_SQL[ORIGINAL_AUTHORS_SQL.index('SELECT s.*'):]
            sql='CREATE TABLE actual AS '+sql.replace('INTO #share_transformed ','').replace('#portal_motivation_sales','prepared').replace('dbo.Subdivisions','Subdivisions')
            db.execute(sql)
            saved=db.execute('SELECT Subdivision,[Даичи_АвторСделкиНаименование],Price,PriceRUR,AmountUSDIt_ITW,BallsOuterUSD,AmountExwAEUSD FROM actual ORDER BY ShareSourceRow').fetchall()
            self.assertEqual(saved,original)
            self.assertEqual(db.execute('SELECT DISTINCT ShareWeight FROM actual').fetchall(),[(1,)])
        finally:db.close()
