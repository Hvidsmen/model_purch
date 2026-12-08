from copy import deepcopy
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4
import sqlite3,re
from django.test import SimpleTestCase,TestCase
from django.core.exceptions import ValidationError
from django.urls import reverse
from base.testing import authorize_admin
from .services import individual_rules as rules
from .models import GlobalCoeffVersion,Subdivision,Chanel,DirectorEmployee,Goods


def rule(**changes):
    return dict(id=str(uuid4()),author='Павлов',subdivision='Д-Урал',kind='Директора',
                **{'from':'2026-07-01','to':'2026-12-31','planning_groups':['VRF','VRF ACC','PROF ACC','VENT'],'excluded_channels':['ДПП']},**changes)


class RuleValidationTests(SimpleTestCase):
    def test_overlap_same_identity_rejected_other_people_or_kind_allowed(self):
        first=rule();second=rule()
        with self.assertRaises(ValidationError):rules.validate([first,second])
        second['author']='Другой';rules.validate([first,second])
        second['author']='Павлов';second['kind']='Кураторы';rules.validate([first,second])
        second['kind']='Директора';second['from']='2027-01-01';second['to']=''
        rules.validate([first,second])

    def test_empty_groups_and_channels_are_valid_and_invalid_dates_rejected(self):
        value=rule();value['planning_groups']=[];value['excluded_channels']=[]
        rules.validate([value]);value['to']='2025-01-01'
        with self.assertRaises(ValidationError):rules.validate([value])

    def test_frozen_rules_clipped_to_approved_version_intervals_and_deepcopied(self):
        value=rule();value['from']='2026-01-01'
        old=SimpleNamespace(pk=1,effective_from=date(2026,1,1),individual_rules=[value])
        new=SimpleNamespace(pk=2,effective_from=date(2026,10,1),individual_rules=[])
        frozen=rules.frozen([old,new]);self.assertEqual(frozen[0]['to_exclusive'],'2026-10-01')
        value['planning_groups'].clear();self.assertTrue(frozen[0]['planning_groups'])

    def test_sql_filters_both_sources_before_aggregation_and_preserves_others(self):
        source="SELECT 1 INTO #fact; IF OBJECT_ID('DataWH.motivation.Fact') IS NOT NULL DROP TABLE motivation.Fact; SELECT 1 INTO #plan; IF OBJECT_ID('DataWH.motivation.PlanFact') IS NOT NULL DROP TABLE motivation.PlanFact; SELECT 1 INTO #pf_base; SELECT SUM(СуммаОтгрузокUSD) OVER(PARTITION BY Подразделение,Год,ТипКоэф) FROM #pf_base;"
        changed=rules.patch(source)
        self.assertLess(changed.index('DELETE p FROM #fact'),changed.index("IF OBJECT_ID('DataWH.motivation.PlanFact')"))
        self.assertEqual(changed,rules.patch(changed))
        self.assertEqual(rules.strip(changed),source)
        with self.assertRaises(ValidationError):rules.patch('SELECT 1')
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.executescript('''CREATE TABLE r(Id,DateFrom,DateTo,Author,Subdivision,Kind);
 CREATE TABLE rGroups(RuleId,Value_);CREATE TABLE rChannels(RuleId,Value_);
 CREATE TABLE fact(АвторСделки,Подразделение,ТипКоэф,ДатаЗакрытияСделки,ГруппаПлановПродаж,Канал,amount);
 CREATE TABLE plan(АвторСделки,Подразделение,TypeCoeff_,ДатаЗакрытияСделки,ГруппаПлановПродаж,Канал,amount);''')
        db.execute('INSERT INTO r VALUES(1,?,?,?,?,?)',('2026-07-01','2027-01-01','Павлов','Д-Урал','Директора'))
        db.execute("INSERT INTO rGroups VALUES(1,'VRF')");db.execute("INSERT INTO rChannels VALUES(1,'ДПП')")
        records=[('Павлов','Д-Урал','Директора','2026-08-01','VRF','ОПТ',100),
                 ('Павлов','Д-Урал','Директора','2026-08-01','RAC','ОПТ',200),
                 ('Павлов','Д-Урал','Директора','2026-08-01','VRF','ДПП',300),
                 ('Другой','Д-Урал','Директора','2026-08-01','RAC','ДПП',400),
                 ('Павлов','Д-Урал','Директора','2026-06-01','RAC','ДПП',500)]
        from .services.motivation_exclusions import group_sql
        for table in ('fact','plan'):
            db.executemany('INSERT INTO '+table+' VALUES(?,?,?,?,?,?,?)',records)
            query=re.search(r'DELETE p FROM #'+table+r' p WHERE ([\s\S]*?);',changed).group(1)
            query=query.replace(rules.TABLE,'r').replace("N'","'")
            query=query.replace(group_sql('p.[ГруппаПлановПродаж]').replace("N'","'"),'UPPER(TRIM(p.[ГруппаПлановПродаж]))')
            db.execute('DELETE FROM '+table+' AS p WHERE '+query)
            self.assertEqual(db.execute('SELECT SUM(amount) FROM '+table).fetchone()[0],1000)

    def test_plan_and_fact_share_group_channel_and_date_limits(self):
        value=rule();version=SimpleNamespace(individual_rules=[value])
        line=SimpleNamespace(plan_date=date(2026,8,1),planning_group_sales='2. VRF',
            segment_amounts={'channels':{'ОПТ':['100','0','0','0','0'],'ДПП':['300','0','0','0','0']}},source_subdivisions={})
        self.assertEqual(rules.plan_amounts(version,'Павлов','Д-Урал','Директора',line),[D(100),D(0),D(0),D(0),D(0)])
        self.assertEqual(rules.plan_amounts(version,'Другой','Д-Урал','Директора',line)[0],400)
        curator=deepcopy(value);curator['kind']='Кураторы'
        self.assertEqual(rules.plan_amounts(SimpleNamespace(individual_rules=[curator]),'Павлов','Д-Урал','Кураторы',line)[0],100)
        line.planning_group_sales='1. RAC'
        self.assertEqual(sum(rules.plan_amounts(version,'Павлов','Д-Урал','Директора',line)),0)
        line.plan_date=date(2026,6,1)
        self.assertEqual(rules.plan_amounts(version,'Павлов','Д-Урал','Директора',line)[0],400)

    def test_department_windows_do_not_mix_restricted_and_other_directors(self):
        source="SELECT 1 INTO #fact; IF OBJECT_ID('DataWH.motivation.Fact') IS NOT NULL DROP TABLE motivation.Fact; SELECT 1 INTO #plan; IF OBJECT_ID('DataWH.motivation.PlanFact') IS NOT NULL DROP TABLE motivation.PlanFact; SELECT АвторСделки,SUM(СуммаОтгрузокUSD) OVER(PARTITION BY Подразделение,Год,ТипКоэф)/SUM(СуммаПланUSD) OVER(PARTITION BY Подразделение,Год,ТипКоэф) AS Execution_ FROM #pf_base;"
        changed=rules.patch(source)
        query=changed[changed.index('SELECT АвторСделки,'):].replace('#pf_base','pf_base').replace('@PortalIndividualScopeMain','1').replace("N'","'")
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE pf_base(Подразделение,Год,ТипКоэф,АвторСделки,СуммаОтгрузокUSD REAL,СуммаПланUSD REAL)')
            db.executemany('INSERT INTO pf_base VALUES(?,?,?,?,?,?)',[
                ('Д-Урал',2026,'Директора','Павлов',90,100),('Д-Урал',2026,'Директора','Другой',90,1000),
                ('Д-Урал',2026,'Политики','Политик 1',20,100),('Д-Урал',2026,'Политики','Политик 2',80,100)])
            result=dict(db.execute(query))
            self.assertAlmostEqual(result['Павлов'],.9)
            self.assertAlmostEqual(result['Другой'],.09)
            self.assertAlmostEqual(result['Политик 1'],.5)
            self.assertAlmostEqual(result['Политик 2'],.5)
        self.assertEqual(rules.strip(changed),source)

    def test_sql_install_values_are_bound_not_interpolated(self):
        cursor=Mock();value=rule();value['author']="O'Brien"
        snapshot=rules.frozen([SimpleNamespace(pk=1,effective_from=date(2026,1,1),individual_rules=[value])])
        rules.install(cursor,snapshot)
        self.assertTrue(any("O'Brien" in call.args for call in cursor.execute.call_args_list))
        self.assertFalse(any("O'Brien" in call.args[0] for call in cursor.execute.call_args_list))


class RuleVersionTests(TestCase):
    def setUp(self):
        self.actor=authorize_admin(self.client)
        from .services.versions import create_version
        latest=GlobalCoeffVersion.objects.order_by('-pk').first()
        self.version=create_version(date(2026,1,1),source_version=latest.pk) if latest else GlobalCoeffVersion.objects.create(effective_from=date(2001,1,1))
        self.channel=Chanel.objects.create(chanel_name='ДПП')
        self.branch=Subdivision.objects.create(subdivision_key='Д-Урал',subdivision_name='Д-Урал',subdivision_global='Д-Урал',chanel=self.channel)
        self.employee=DirectorEmployee.objects.create(full_name='Павлов');self.employee.subdivisions.add(self.branch)

    def test_save_copy_revision_and_old_version_readonly(self):
        value=rule();value.pop('id')
        saved=rules.save(self.actor,self.version.pk,self.version.revision,row=value)
        self.assertEqual(saved.revision,self.version.revision+1)
        with self.assertRaises(ValidationError):rules.save(self.actor,self.version.pk,self.version.revision,row=value)
        frozen=rules.frozen([saved])
        from .services.versions import create_version
        copied=create_version(date(2027,1,1),source_version=saved.pk)
        self.assertEqual(copied.individual_rules,saved.individual_rules)
        with self.assertRaises(ValidationError):rules.save(self.actor,saved.pk,saved.revision,delete_id=saved.individual_rules[0]['id'])
        copied.individual_rules=[];copied.save()
        self.assertEqual(len(frozen),1)

    def test_approval_and_export_fingerprints_include_individual_rules(self):
        from .services.approval import state_digest
        from .services.workflow import export_snapshot
        from .services.review_workflow import fingerprint,snapshot
        before=state_digest(self.version,None)
        review=snapshot(self.version)
        value=rule();value.pop('id');rules.save(self.actor,self.version.pk,self.version.revision,row=value)
        self.version.refresh_from_db()
        self.assertNotEqual(before,state_digest(self.version,None))
        self.assertNotEqual(review,snapshot(self.version))

    def test_approved_rules_are_immutable_and_financier_has_readonly_access(self):
        from django.db.models import QuerySet
        from django.contrib.auth.models import User,Group
        from base.access import FINANCIER,ensure_roles
        value=rule();value.pop('id');rules.save(self.actor,self.version.pk,self.version.revision,row=value)
        QuerySet.update(GlobalCoeffVersion.objects.filter(pk=self.version.pk),status='approved')
        self.version.refresh_from_db()
        original=deepcopy(self.version.individual_rules)
        self.version.individual_rules=[]
        with self.assertRaises(ValidationError):self.version.save()
        ensure_roles();user=User.objects.create_user('individual-financier');user.groups.add(Group.objects.get(name=FINANCIER))
        self.client.force_login(user)
        url=reverse('motivation_individual_rules')
        page=self.client.get(url,{'version':self.version.pk});self.assertEqual(page.status_code,200)
        self.assertNotContains(page,'Сохранить в черновике')
        self.assertEqual(self.client.post(url,{'version':self.version.pk,'action':'delete','rule_id':original[0]['id']}).status_code,403)
        self.version.refresh_from_db();self.assertEqual(self.version.individual_rules,original)

    def test_ui_can_add_edit_delete_and_blocks_stale_or_overlapping_rules(self):
        url=reverse('motivation_individual_rules')
        page=self.client.get(url,{'version':self.version.pk});self.assertEqual(page.status_code,200)
        data={'version':self.version.pk,'revision':self.version.revision,'author':'Павлов','kind':'Директора','subdivision':'Д-Урал',
              'date_from':'2026-07-01','date_to':'2026-12-31','excluded_channels':['ДПП']}
        page=self.client.post(url,data);self.assertEqual(page.status_code,302)
        self.version.refresh_from_db();self.assertEqual(len(self.version.individual_rules),1)
        data['revision']=self.version.revision
        page=self.client.post(url,data);self.assertEqual(page.status_code,200);self.assertContains(page,'пересекаются')
        value=self.version.individual_rules[0]
        page=self.client.get(url,{'version':self.version.pk,'edit':value['id']});self.assertEqual(page.status_code,200)
        page=self.client.post(url,{'version':self.version.pk,'revision':self.version.revision,'action':'delete','rule_id':value['id']})
        self.assertEqual(page.status_code,302);self.version.refresh_from_db();self.assertEqual(self.version.individual_rules,[])
