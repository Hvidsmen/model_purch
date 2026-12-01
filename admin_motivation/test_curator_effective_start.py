from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock,patch
import sqlite3
from django.db.models import QuerySet
from django.test import TestCase,SimpleTestCase
from . import test_curators as fixtures
from .models import CuratorCoefficient,GlobalCoeffVersion
from .services import curator_sql,curators


class CuratorStartExportTests(TestCase):
    setUp=fixtures.CuratorTests.setUp
    save=fixtures.CuratorTests.save
    approve=fixtures.CuratorTests.approve

    def exported(self):
        cursor=Mock()
        curator_sql.export_assignments(cursor)
        self.assertIn('ALTER TABLE',cursor.execute.call_args.args[0])
        return {row[1]:row[3] for row in cursor.executemany.call_args.args[1]}

    def test_only_approved_personal_rates_start_each_assignment(self):
        from .services.versions import create_version
        self.save(self.a,'1')
        earlier=self.version
        self.version=create_version(date(2027,1,1),source_version=earlier.pk)
        self.save(self.a,'0')
        self.assertEqual(self.exported(),{'Д-Москва':None,'ТЕРМОТРЕЙД':None})
        self.approve()
        self.assertEqual(self.exported(),{'Д-Москва':date(2027,1,1),'ТЕРМОТРЕЙД':None})
        # An earlier draft does not move the start back into 2026.
        QuerySet.update(GlobalCoeffVersion.objects.filter(pk=earlier.pk),status='approved')
        self.assertEqual(self.exported()['Д-Москва'],date(2026,1,1))
        self.assertEqual(curators.snapshot()['activation_policy'],'approved-personal-start-v1')


class CuratorStartSQLTests(SimpleTestCase):
    def test_same_branch_future_colleague_and_missing_rates_are_not_activated(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE assignments(EmployeeCode text,Subdivision text,EffectiveFrom date)')
        db.executemany('INSERT INTO assignments VALUES(?,?,?)',[
            ('future','branch','2027-01-01'),('later','branch','2027-07-01'),
            ('unset','branch',None),('existing','branch','2026-01-01')])
        query='SELECT a.EmployeeCode FROM assignments a WHERE '+curator_sql.started_before('a','?')+' ORDER BY 1'
        self.assertEqual(db.execute(query,('2027-01-01',)).fetchall(),[('existing',)])
        self.assertEqual(db.execute(query,('2027-07-01',)).fetchall(),[('existing',),('future',)])
        self.assertEqual(db.execute(query,('2028-01-01',)).fetchall(),[('existing',),('future',),('later',)])
        with patch('admin_motivation.services.curators.enabled',return_value=True):
            for variant in ('main','all_2026','separate_2026'):
                sql=curator_sql.append_to_procedure(fixtures.CuratorSQLTests().definition(),variant)
                self.assertEqual(sql.count(curator_sql.started_before('a','DATEFROMPARTS(@FactYear+1,1,1)')),2)
                self.assertIn('THROW 50081',sql)

    def test_shareholder_cutoff_does_not_run_future_pairs(self):
        cursor=Mock();cursor.fetchall.return_value=[]
        run=SimpleNamespace(as_of=date(2026,6,30))
        with patch('admin_motivation.services.curators.enabled',return_value=True),patch('admin_motivation.services.shareholder_regions.enabled',return_value=False),patch.object(curator_sql,'pair_batch') as batch:
            self.assertEqual(curator_sql.shareholder_snapshots(run,cursor,'',Mock()),0)
        query,cutoff=cursor.execute.call_args.args
        self.assertIn(curator_sql.started_before('a','?'),query)
        self.assertEqual(cutoff,date(2026,7,1))
        batch.assert_not_called()

    def test_remote_guard_rejects_future_rates_for_an_already_started_pair(self):
        batch=curator_sql.pair_batch(fixtures.CuratorSQLTests().definition())
        query=batch[batch.index('SELECT sc.* INTO #curator_coeff'):batch.index('\nIF EXISTS(SELECT 1 FROM #curator_request')]
        query=query.replace(' INTO #curator_coeff','').replace('DataWH.motivation.vSubdivisionMotiveCoeffTo','rates').replace('#curator_request','requests').replace('#share_parameters','parameters').replace("N'","'")
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.create_function('DATEFROMPARTS',3,lambda y,m,d:date(y,m,d).isoformat())
        db.execute('CREATE TABLE rates(TypeCoeff text,EmployeeCode text,Subdivision text,DateFrom date,DateTo date)')
        db.execute('CREATE TABLE requests(EmployeeCode text,Subdivision text)')
        db.execute("INSERT INTO requests VALUES('person','branch')")
        db.execute('CREATE TABLE parameters(FactYear int,Cutoff date)')
        db.execute("INSERT INTO parameters VALUES(2026,'2027-01-01')")
        db.execute("INSERT INTO rates VALUES('Кураторы','person','branch','2027-01-01','2099-12-31')")
        self.assertEqual(db.execute(query).fetchall(),[])
        db.execute("INSERT INTO rates VALUES('Кураторы','person','branch','2026-01-01','2026-12-31')")
        self.assertEqual(len(db.execute(query).fetchall()),1)
