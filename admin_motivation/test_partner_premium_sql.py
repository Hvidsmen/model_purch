import sqlite3
from unittest.mock import patch
from django.test import SimpleTestCase
from .services.partner_premium_sql import snapshot_sql,KEYS


class PartnerSQLTests(SimpleTestCase):
    def database(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.create_function('LOWER',1,lambda value:value.lower() if value is not None else None)
        common={key:('A' if key=='Подразделение' else 'Иванов' if key=='АвторСделки' else 2026 if key=='Год' else '1. RAC' if key=='ГруппаПлановПродаж' else 'G' if key=='ГруппаТоваров' else 'B' if key=='Марка' else 'Политики' if key=='ТипКоэф' else 'Подразделение') for key in KEYS}
        def create(name,extra):db.execute('CREATE TABLE '+name+'('+','.join('['+key+']' for key in (*KEYS,*extra))+')')
        rfields=('КварталМотивации','СуммаМотивацииUSD','СуммаМотивацииUSDУчетПроцента','СуммаМотивацииRUR','СуммаМотивацииRURУчетПроцента','Остаток','ОстатокRUR')
        ffields=('Квартал','Партнер','Модель','СуммаОтгрузокUSD','СуммаМотивацииUSD','AmountRURMotive')
        create('share_report',rfields);create('share_fact',ffields);create('share_eligibility',('YearEligible',))
        db.execute('CREATE TABLE share_parameters(QuarterShare,YearShare)');db.execute('INSERT INTO share_parameters VALUES(.8,.2)')
        def insert(name,extra):
            values={**common,**extra};db.execute('INSERT INTO '+name+' ('+','.join('['+k+']' for k in values)+') VALUES('+','.join('?' for _ in values)+')',list(values.values()))
        for label,possible,paid in [('1 Квартал',100,100),('2 Квартал',200,0),('Год',75,75)]:
            insert('share_report',dict(zip(rfields,[label,possible,paid,possible*100,paid*100,0,0])))
        # Partner A has smaller turnover but larger Q1 premium contribution.
        for quarter,partner,motive,shipments in [(1,'A',100,1000),(1,'B',25,9999),(2,'A',100,1000),(2,'B',150,3000)]:
            insert('share_fact',dict(zip(ffields,[quarter,partner,partner+' model',shipments,motive,motive*100])))
        insert('share_eligibility',{'YearEligible':1})
        return db,insert

    def execute(self,db,original=True):
        with patch('admin_motivation.services.motivation_exclusions.sql_allowed',return_value='1=1'):
            sql=snapshot_sql('Политики','combined',original).replace('#share_','share_').replace("N'","'").replace("CAST(Code AS nvarchar(1))+' Квартал'","CAST(Code AS TEXT)||' Квартал'")
        cur=db.execute(sql)
        return [dict(zip([c[0] for c in cur.description],row)) for row in cur.fetchall()]

    def test_same_participation_exclusions_as_saved_closed_deals_are_applied(self):
        sql=snapshot_sql('Политики','combined',True)
        self.assertIn('f.[Канал]',sql)
        self.assertIn('f.[ГруппаПлановПродаж]',sql)
        self.assertIn("N'ДПП'",sql)
        self.assertIn("N'HEAT'",sql)

    def test_paid_and_year_catchup_follow_native_premiums_not_turnover(self):
        db,_=self.database();rows=self.execute(db)
        first={r['Партнер']:r for r in rows if r['Code']==1}
        self.assertAlmostEqual(first['A']['СуммаМотивацииUSDУчетПроцента'],80)
        self.assertAlmostEqual(first['B']['СуммаМотивацииUSDУчетПроцента'],20)
        year={r['Партнер']:r for r in rows if r['Code']==5}
        self.assertAlmostEqual(year['A']['СуммаМотивацииUSDУчетПроцента']+year['A']['Остаток'],120)
        self.assertAlmostEqual(year['B']['СуммаМотивацииUSDУчетПроцента']+year['B']['Остаток'],155)
        self.assertAlmostEqual(sum(r['СуммаМотивацииRURУчетПроцента']+r['ОстатокRUR'] for r in rows),37500)
        self.assertFalse(any(r['Unallocated'] for r in rows))

    def test_failed_annual_gate_does_not_allocate_catchup(self):
        db,_=self.database()
        db.execute('UPDATE share_eligibility SET YearEligible=0')
        db.execute("UPDATE share_report SET [СуммаМотивацииUSDУчетПроцента]=0,[СуммаМотивацииRURУчетПроцента]=0 WHERE [КварталМотивации]='Год'")
        rows=self.execute(db)
        self.assertEqual(sum(r['Остаток'] for r in rows),0)
        self.assertEqual(sum(r['СуммаМотивацииUSDУчетПроцента'] for r in rows),100)

    def test_signed_q1_contributions_can_cancel_without_losing_partner_amounts(self):
        db,_=self.database()
        db.execute("UPDATE share_fact SET [СуммаМотивацииUSD]=CASE WHEN [Партнер]='A' THEN 50 ELSE -50 END,[AmountRURMotive]=CASE WHEN [Партнер]='A' THEN 5000 ELSE -5000 END WHERE [Квартал]=1")
        db.execute("UPDATE share_report SET [СуммаМотивацииUSD]=0,[СуммаМотивацииUSDУчетПроцента]=0,[СуммаМотивацииRUR]=0,[СуммаМотивацииRURУчетПроцента]=0 WHERE [КварталМотивации]='1 Квартал'")
        db.execute("UPDATE share_report SET [СуммаМотивацииUSD]=50,[СуммаМотивацииUSDУчетПроцента]=50,[СуммаМотивацииRUR]=5000,[СуммаМотивацииRURУчетПроцента]=5000 WHERE [КварталМотивации]='Год'")
        rows=self.execute(db)
        q1={r['Партнер']:r['СуммаМотивацииUSDУчетПроцента'] for r in rows if r['Code']==1}
        self.assertEqual(q1,{'A':40,'B':-40})
        self.assertEqual(sum(r['СуммаМотивацииUSDУчетПроцента']+r['Остаток'] for r in rows),250)

    def test_unmatched_payout_is_explicit_unassigned_row(self):
        db,insert=self.database()
        insert('share_report',{'ГруппаПлановПродаж':'9. OTHER','КварталМотивации':'1 Квартал','СуммаМотивацииUSD':10,'СуммаМотивацииUSDУчетПроцента':10,'СуммаМотивацииRUR':1000,'СуммаМотивацииRURУчетПроцента':1000,'Остаток':0,'ОстатокRUR':0})
        rows=self.execute(db)
        residual=[r for r in rows if r['Unallocated']]
        self.assertEqual(len(residual),1)
        self.assertEqual(residual[0]['Партнер'],'Без привязки к партнёру')
        self.assertEqual(residual[0]['СуммаМотивацииUSDУчетПроцента'],10)

    def test_legacy_bonus_path_does_not_add_original_catchup(self):
        db,_=self.database();rows=self.execute(db,False)
        self.assertAlmostEqual(sum(r['СуммаМотивацииUSDУчетПроцента']+r['Остаток'] for r in rows),175)
