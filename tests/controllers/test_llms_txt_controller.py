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

from unittest.mock import patch

from tests.base_test import BaseTest
from tests.controllers.test_dcat_catalog import CATALOG_SETTINGS


class TestLlmsTxtController(BaseTest):
    def _get_llms_txt(self):
        with self.client:
            response = self.client.get("/llms.txt")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content_type.startswith("text/plain"))
        return response.data.decode("utf-8")

    def test_llms_txt(self):
        with patch.dict(self.app.config, {"EXPORT_MODELS": ["dats"]}):
            text = self._get_llms_txt()
        title = self.app.config.get("TITLE", "Data Catalogue")
        self.assertTrue(text.startswith(f"# {title}\n"))
        self.assertIn("\n> ", text)
        self.assertNotIn("/api/", text)
        self.assertIn("/e/<entity>/<id>/export?model=<model>&format=<format>", text)
        self.assertIn("`dats`: [DATS]", text)
        self.assertNotIn("DCAT", text)
        self.assertIn("sitemap.xml", text)
        self.assertIn("former identifiers", text)
        # plain text: nothing is HTML-escaped
        self.assertNotIn("&lt;", text)

    def test_llms_txt_mentions_dcat(self):
        with patch.dict(self.app.config, CATALOG_SETTINGS):
            text = self._get_llms_txt()
        self.assertIn("`dcat-ap-lu`: [DCAT-AP-LU]", text)
        self.assertIn("open access datasets only", text)
        self.assertIn("[DCAT-AP-LU catalogue](", text)
        self.assertIn("/dcat)", text)
