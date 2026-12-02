#  DataCatalog
#  Copyright (C) 2020  University of Luxembourg
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as
#  published by the Free Software Foundation, either version 3 of the
#  License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

import os
import re
import threading
from unittest.mock import patch

from datacatalog import app
from datacatalog.connector.json_connector import JSONConnector
from datacatalog.controllers.sitemap_generator import generate_sitemap
from datacatalog.importer.entities_importer import EntitiesImporter
from datacatalog.models.dataset import Dataset
from datacatalog.urls import base_url
from tests.base_test import BaseTest, get_resource_path

HOST = "datacatalogue-test.lcsb.uni.lu"


class TestSitemapUrls(BaseTest):
    """
    `flask generate_sitemaps` runs outside a request, where url_for builds absolute
    URLs from SERVER_NAME: the sitemap must still list each URL with its host once.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        solr_orm = app.config["_solr_orm"]
        solr_orm.delete_fields()
        solr_orm.create_fields()
        solr_orm.delete(query="*:*")
        connector = JSONConnector(
            os.path.join(get_resource_path("records.json")), Dataset
        )
        EntitiesImporter([connector]).import_all()

    def _sitemap_outside_a_request(self, base):
        """
        Like the CLI command: an app context only. The tests run inside a request
        context (conftest), which a new thread doesn't inherit.
        """
        result = {}

        def generate():
            with app.app_context():
                result["sitemap"] = generate_sitemap()

        with patch.dict(
            app.config,
            {"BASE_URL": base, "SERVER_NAME": HOST, "PREFERRED_URL_SCHEME": "https"},
        ):
            thread = threading.Thread(target=generate)
            thread.start()
            thread.join()
        return result["sitemap"]

    def test_host_once_with_server_name_set(self):
        dataset = next(Dataset.query.all())
        for base in [f"https://{HOST}", f"https://{HOST}/", HOST]:
            with self.subTest(base=base):
                sitemap = self._sitemap_outside_a_request(base)
                locs = re.findall(r"<loc>(.*?)</loc>", sitemap)
                self.assertTrue(locs)
                for loc in locs:
                    self.assertEqual(1, loc.count(HOST), loc)
                    self.assertTrue(loc.startswith(f"https://{HOST}/"), loc)
                self.assertIn(f"https://{HOST}/e/dataset/{dataset.id}", locs)
                self.assertIn(f"https://{HOST}/datasets", locs)


class TestBaseUrl(BaseTest):
    def test_forms_of_the_setting(self):
        cases = {
            f"https://{HOST}": f"https://{HOST}",
            f"https://{HOST}/": f"https://{HOST}",
            HOST: f"https://{HOST}",
        }
        for configured, expected in cases.items():
            with (
                self.subTest(configured=configured),
                patch.dict(app.config, {"BASE_URL": configured, "SCHEME": "https"}),
            ):
                self.assertEqual(expected, base_url())

    def test_without_the_setting(self):
        with (
            patch.dict(app.config, {"BASE_URL": ""}),
            app.test_request_context(base_url=f"https://{HOST}"),
        ):
            self.assertEqual(f"https://{HOST}", base_url())
