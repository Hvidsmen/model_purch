import os
from decimal import Decimal as D
from pathlib import Path
from unittest import skipUnless
from django.test import SimpleTestCase
from django.template.loader import render_to_string


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Browser checks are opt-in')
class GoalSpanBrowserTests(SimpleTestCase):
    def test_combined_goal_covers_q4_and_year_premiums_at_wide_and_narrow_widths(self):
        from playwright.sync_api import sync_playwright
        common=dict(kind='Политики',plan=D(100),fact=D(50),remaining=D(50),ratio=D('.5'),progress=50,personal_plan=True)
        goals=[{**common,'period':str(i)+' квартал'} for i in range(1,5)]+[{**common,'period':'Год'},{**common,'period':'Итого','is_total':True}]
        cards=[dict(code=str(i),label=str(i)+' кв.' if i<5 else 'Год',amount=D(0),total=D(0),possible=D(10),type_totals=[],links={}) for i in range(1,6)]
        presentation=dict(goals_with_total=goals,period_cards=cards,total=D(0),possible=D(10),type_totals=[])
        context=dict(presentation=presentation,ledger={'currency':'USD'},shareholder_report=True,single_personal=True,combine_personal_explanations=True)
        html=''.join(render_to_string('admin_motivation/reports_next/'+name,context) for name in ('_my_goals.html','_my_periods.html'))
        css=Path(__file__).parent.joinpath('static/admin_motivation/reports_next.css').read_text()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page()
                for width in (1680,1100,390):
                    page.set_viewport_size({'width':width,'height':1000})
                    page.set_content('<style>body{margin:0}'+css+'</style><div class="content-wrapper"><section class="nr-page">'+html+'</section></div>')
                    combined=page.locator('.nr-goal-combined').bounding_box()
                    premium=page.locator('.nr-personal-horizontal').nth(1).locator('article')
                    q4=premium.nth(3).bounding_box();year=premium.nth(4).bounding_box()
                    self.assertAlmostEqual(combined['x'],q4['x'],delta=1)
                    self.assertAlmostEqual(combined['x']+combined['width'],year['x']+year['width'],delta=1)
                    goal_total=page.locator('.nr-personal-horizontal').first.locator('article').last.bounding_box()
                    premium_total=premium.last.bounding_box()
                    self.assertAlmostEqual(goal_total['x'],premium_total['x'],delta=1)
            finally:browser.close()
