from tempfile import TemporaryDirectory
from stock_age import release
import gzip
from unittest.mock import patch

import pyodbc
from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase, RequestFactory
from django.urls import reverse

from .access import ANALYST, ADMIN, ensure_roles
from .models import UserProjectAccess
from .split_monitoring_views import admin_toolbar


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
        self.assertEqual(admin_toolbar(req, body), body)
        self.user.user_permissions.add(self.cost)
        req.user = User.objects.get(pk=self.user.pk)
        nav = admin_toolbar(req, body).decode()
        self.assertIn(self.url, nav)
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
        self.assertContains(self.client.get(url), "Обновить возраст остатков из GitHub")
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
