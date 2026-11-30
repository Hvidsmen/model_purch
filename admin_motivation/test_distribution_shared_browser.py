from pathlib import Path
from unittest import TestCase,skipUnless
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright=None


@skipUnless(sync_playwright and Path('/usr/bin/chromium').exists(),'Chromium required')
class SharedPoolBrowserTests(TestCase):
    def test_common_pool_floor_and_independent_payment(self):
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            page=browser.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            cards=''.join(f'<article data-pool-payment="{payment}" data-fund-amount="300" data-fixed-allocated="0"><span data-allocated></span><span data-remaining></span></article>' for payment in ('annual','catchup'))
            inputs=''.join(f'<input name="{payment}_{kind}" value="100.00" data-shared-input data-rebalance-kind="{kind}" data-rebalance-payment="{payment}" data-minimum="{0 if kind=="sales" else 75}.00" data-original="100.00">' for payment in ('annual','catchup') for kind in ('sales','policies','directors'))
            page.set_content(cards+'<form>'+inputs+'</form>')
            page.add_script_tag(path=str(Path(__file__).parent/'static/admin_motivation/distribution_shared.js'))
            ranges=page.locator('input[type=range]')
            ranges.nth(1).press('Home')
            self.assertEqual(page.locator('[name=annual_policies]').input_value(),'75.00')
            self.assertEqual(page.locator('[data-pool-payment=annual] [data-remaining]').inner_text(),'25,00')
            ranges.nth(3).press('End')
            self.assertEqual(page.locator('[name=catchup_sales]').input_value(),'100.00')
            ranges.nth(0).press('End')
            self.assertEqual(page.locator('[name=annual_sales]').input_value(),'125.00')
            self.assertEqual(page.locator('[data-pool-payment=annual] [data-remaining]').inner_text(),'0,00')
            ranges.nth(1).press('ArrowLeft')
            self.assertEqual(page.locator('[name=annual_policies]').input_value(),'75.00')
            page.locator('[name=annual_directors]').fill('74.99')
            self.assertFalse(page.locator('form').evaluate('(form)=>form.checkValidity()'))
            page.locator('[name=annual_directors]').fill('100.00')
            page.locator('[name=annual_sales]').fill('126.00')
            self.assertFalse(page.locator('form').evaluate('(form)=>form.checkValidity()'))
            page.locator('[name=annual_sales]').fill('125.00')
            self.assertTrue(page.locator('form').evaluate('(form)=>form.checkValidity()'))
            self.assertFalse(errors)
            browser.close()

    def test_relative_amounts_apply_once_and_preserve_budget_and_minimum(self):
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            page=browser.new_page()
            cards=''.join(f'<article data-pool-payment="{payment}" data-fund-amount="300" data-fixed-allocated="0"><span data-allocated></span><span data-remaining></span></article>' for payment in ('annual','catchup'))
            inputs=''.join(f'<input name="{payment}_{kind}" value="100.00" data-shared-input data-rebalance-kind="{kind}" data-rebalance-payment="{payment}" data-minimum="{0 if kind=="sales" else 75}.00" data-original="100.00">' for payment in ('annual','catchup') for kind in ('sales','policies','directors'))
            page.set_content(cards+'<form>'+inputs+'<button>Сохранить</button></form>')
            page.add_script_tag(path=str(Path(__file__).parent/'static/admin_motivation/distribution_shared.js'))
            page.evaluate("window.saved=[];document.querySelector('form').addEventListener('submit',e=>{e.preventDefault();window.saved.push(Object.fromEntries(new FormData(e.target)));});")
            policy=page.locator('[name=annual_policies]');sales=page.locator('[name=annual_sales]')
            policy.fill('-3');policy.press('Enter')
            self.assertEqual(policy.input_value(),'97.00')
            self.assertEqual(page.evaluate('saved.length'),0)
            sales.fill('+ 3');sales.press('Enter');sales.press('Tab')
            self.assertEqual(sales.input_value(),'103.00')
            self.assertEqual(page.locator('[data-pool-payment=annual] [data-remaining]').inner_text(),'0,00')
            sales.fill('+1');sales.press('Tab')
            self.assertFalse(sales.evaluate('(i)=>i.validity.valid'))
            self.assertEqual(page.locator('[data-pool-payment=annual] [data-allocated]').inner_text(),'300,00')
            sales.fill('103.00');policy.fill('-30');policy.press('Tab')
            self.assertFalse(policy.evaluate('(i)=>i.validity.valid'))
            policy.fill('97.00');policy.fill('-3,50');policy.press('Tab')
            self.assertEqual(policy.input_value(),'93.50')
            sales.fill('+3,50');page.get_by_role('button',name='Сохранить').click()
            self.assertEqual(sales.input_value(),'106.50')
            self.assertEqual(page.evaluate('saved[0].annual_sales'),'106.50')
            self.assertEqual(page.locator('[name=catchup_sales]').input_value(),'100.00')
            self.assertEqual(page.locator('[data-pool-payment=catchup] [data-remaining]').inner_text(),'0,00')
            browser.close()

    def test_employee_search_preserves_hidden_values_and_form_submission(self):
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            page=browser.new_page()
            page.set_content('<form><div data-employee-filter><input type="search" data-employee-search><button type="button" data-employee-clear>Сбросить</button><span data-employee-count></span></div><p data-employee-empty hidden>Нет совпадений</p><table><tr data-distribution-employee="Семёнов Иван"><td><input name="one" value="100"></td></tr><tr data-distribution-employee="Петров Андрей"><td><input name="two" value="200"></td></tr></table><button>Сохранить</button></form>')
            page.add_script_tag(path=str(Path(__file__).parent/'static/admin_motivation/distribution_employee_filter.js'))
            page.locator('[name=two]').fill('203')
            search=page.locator('[data-employee-search]');search.fill('ИВАН семенов')
            self.assertEqual(page.locator('[data-distribution-employee]:visible').count(),1)
            self.assertEqual(page.locator('form').evaluate('(f)=>new FormData(f).get("two")'),'203')
            search.fill('не найден');self.assertTrue(page.locator('[data-employee-empty]').is_visible())
            page.get_by_role('button',name='Сбросить',exact=True).click()
            self.assertEqual(page.locator('[data-distribution-employee]:visible').count(),2)
            self.assertEqual(page.locator('[name=two]').input_value(),'203')
            browser.close()
