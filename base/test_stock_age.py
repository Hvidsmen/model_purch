from unittest import skipIf
from django.conf import settings

from tempfile import TemporaryDirectory
if not settings.PLANNING_SB_APPS:
    from stock_age import release
import gzip
from unittest.mock import patch

import pyodbc
from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase, RequestFactory
from django.urls import reverse

from .access import ANALYST, ADMIN, ensure_roles
from .models import UserProjectAccess
if not settings.PLANNING_SB_APPS:
    from .split_monitoring_views import admin_toolbar


@skipIf(settings.PLANNING_SB_APPS, 'Legacy gateway only')
class StockAgeTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = self.settings(SPLIT_MONITORING_CONFIG=tmp.name + "/runtime.json")
        override.enable()
        self.addCleanup(override.disable)
        self.url = reverse("stock_age:report")
        self.user = User.objects.create_user("viewer")
        self.cost = Permission.objects.get(content_type__app_label="base", codename="view_stock_age_cost")
        self.role = UserProjectAccess.objects.create(user=self.user, project="split_monitoring", role=ANALYST)

    def test_monitor_admin_without_cost_sees_both_sections_but_cannot_read_cost(self):
        self.role.role = ADMIN
        self.role.save()
        req = RequestFactory().get("/split-monitoring/")
        req.user = self.user
        nav = admin_toolbar(req, b"<body><main></main></body>").decode()
        self.assertIn("Статус обновления", nav)
        self.assertIn(">Портал SB</strong>", nav)
        self.assertIn("Карточка линейки RAC", nav)
        self.assertIn("Возраст товарных остатков", nav)
        self.assertIn('aria-disabled="true"', nav)
        self.assertNotIn(self.url, nav)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url + "?data=1").status_code, 403)

    @patch("stock_age.views.store.payload")
    def test_portal_admin_can_view_without_explicit_cost_permission(self, read):
        ensure_roles()
        admin = User.objects.create_user("portal-admin")
        admin.groups.add(Group.objects.get(name=ADMIN))
        self.assertFalse(admin.has_perm("base.view_stock_age_cost"))
        req = RequestFactory().get("/split-monitoring/")
        req.user = admin
        self.assertIn(self.url, admin_toolbar(req, b"<body></body>").decode())
        self.client.force_login(admin)
        with patch("stock_age.release.fetch", return_value=("a"*40, "<body>test</body>")):
            release.install()
        self.assertContains(self.client.get(reverse("split_monitoring_updates")), 'id="age-link"')
        self.assertContains(self.client.get(self.url), "Возраст товарных остатков")
        read.return_value = gzip.compress(b'{"days":[]}')
        self.assertEqual(self.client.get(self.url + "?data=1").json(), {"days": []})

    def test_explicit_cost_only(self):
        ensure_roles()
        group = Group.objects.get(name=ADMIN)
        self.assertNotIn(self.cost, group.permissions.all())
        group.permissions.add(self.cost)
        ensure_roles()
        self.assertIn(self.cost, group.permissions.all())

    @patch("stock_age.views.store.payload")
    def test_both_permissions_required(self, read):
        for suffix in ("", "?data=1"):
            self.assertEqual(self.client.get(self.url+suffix).status_code, 302)
        self.client.force_login(self.user)
        for suffix in ("", "?data=1"):
            self.assertEqual(self.client.get(self.url+suffix).status_code, 403)
        self.role.role = ""
        self.role.save()
        self.user.user_permissions.add(self.cost)
        for suffix in ("", "?data=1"):
            self.assertEqual(self.client.get(self.url+suffix).status_code, 403)
        read.assert_not_called()

    @patch("stock_age.views.store.payload")
    def test_tabs_and_snapshot(self, read):
        req = RequestFactory().get("/split-monitoring/")
        req.user = self.user
        body = b"<body><main></main></body>"
        nav = admin_toolbar(req, body).decode()
        self.assertIn('Карточка линейки RAC', nav)
        self.assertIn('Возраст товарных остатков', nav)
        self.assertIn('Нужен доступ к себестоимости', nav)
        self.assertNotIn(self.url, nav)
        self.user.user_permissions.add(self.cost)
        req.user = User.objects.get(pk=self.user.pk)
        nav = admin_toolbar(req, body).decode()
        self.assertIn(self.url, nav)
        self.assertNotIn("Нужен доступ", nav)
        self.assertNotIn("Обновить из GitHub", nav)
        self.client.force_login(req.user)
        self.assertEqual(self.client.get(self.url).status_code, 503)
        with patch("stock_age.release.fetch", return_value=("a"*40, "<body>test</body>")):
            release.install()
        page = self.client.get(self.url)
        self.assertContains(page, 'Карточка линейки')
        self.assertContains(page, 'Возраст товарных остатков')
        self.assertIn('no-store', page['Cache-Control'])
        read.assert_not_called()
        read.return_value = gzip.compress(b'{"days":[]}')
        url = self.url + "?data=1"
        self.assertEqual(self.client.get(url).json(), {"days":[]})
        response = self.client.get(url, HTTP_ACCEPT_ENCODING="gzip")
        self.assertEqual(response.content, read.return_value)
        self.assertEqual(response["Content-Encoding"], "gzip")
        self.assertIn("no-store", response["Cache-Control"])
        read.side_effect = pyodbc.Error("private")
        self.assertEqual(self.client.get(url).status_code, 503)
        with self.settings(STOCK_AGE_PERMISSION=""):
            self.assertEqual(self.client.get(url).status_code, 403)

    @patch("base.split_monitoring_update_views.start")
    @patch("stock_age.release.fetch")
    def test_isolated_update(self, fetch, card):
        self.client.force_login(self.user)
        url = reverse("split_monitoring_updates")
        form = {"source": "stock-age"}
        self.assertEqual(self.client.post(url, form).status_code, 403)
        fetch.assert_not_called()
        self.role.role = ADMIN
        self.role.save()
        self.assertContains(self.client.get(url), 'id="monitor-update-start"', count=1)
        fetch.return_value = ("b"*40, "<body>demo</body>")
        self.assertContains(self.client.post(url, form, follow=True), "b"*40)
        fetch.side_effect = release.InvalidRelease()
        self.assertEqual(self.client.post(url, form).status_code, 400)
        self.assertEqual(release.current(), "b"*40)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        card.assert_not_called()

    def test_reject_incomplete_assets(self):
        with self.assertRaises(release.InvalidRelease):
            release.assemble(["<body></body>", "", ""])


@skipIf(settings.PLANNING_SB_APPS, 'Legacy gateway only')
class CombinedUpdateTests(TestCase):
    def setUp(self):
        from pathlib import Path
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name)/"runtime.json"

    def run_job(self, card_ok, age_ok):
        from scripts import split_monitoring_update as worker
        with patch.object(worker.subprocess, "Popen"):
            job = worker.start(self.config, 17)
            self.assertTrue(worker.active(worker.status(self.config, job["id"])))
        def finish():
            job.update(state="completed" if card_ok else "failed")
            worker.write(worker.directory(self.config)/job["id"]/"status.json", job)
        with patch.object(worker, "Updater") as card, patch.object(release,"install") as age:
            card.return_value.run.side_effect = finish
            age.return_value = "d"*40
            if not age_ok:
                age.side_effect = release.InvalidRelease()
            worker.run_updates(self.config, job["id"])
            age.assert_called_once_with(self.config)
            card.return_value.run.assert_called_once()
        result = worker.status(self.config, job["id"])
        self.assertFalse(worker.active(result))
        self.assertEqual(result["state"], "completed" if card_ok else "failed")
        self.assertEqual(result["age_state"], "completed" if age_ok else "failed")

    def test_components_finish_independently(self):
        self.run_job(False, True)
        with self.assertLogs(level="ERROR"):
            self.run_job(True, False)
        self.run_job(True, True)
