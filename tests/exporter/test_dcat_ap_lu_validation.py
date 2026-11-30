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

from rdflib import Graph, URIRef
from rdflib.namespace import DCAT, RDF

from datacatalog import app
from datacatalog.commands import register_cli
from datacatalog.exporter.dcat_ap_lu_exporter import DCATAPLUExporter
from datacatalog.models.dataset import Dataset
from tests.base_test import BaseTest

SETTINGS = {
    "EXPORT_DCAT_AP_LU_PUBLISHER_URI": "https://publisher.example.org/",
    "EXPORT_DCAT_AP_LU_PUBLISHER_NAME": "Example publisher",
    "EXPORT_DCAT_AP_LU_CONTACT_POINT_EMAIL": "catalogue@example.org",
    "EXPORT_DCAT_AP_LU_LANGUAGE": "ENG",
    "EXPORT_DCAT_AP_LU_THEMES": ["HEAL"],
}


class TestValidateDCATAPLUCommand(BaseTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.solr_orm = app.config["_solr_orm"]
        cls.solr_orm.delete_fields()
        cls.solr_orm.create_fields()
        # app.py registers the commands when the CLI starts, the tests import the app alone
        if "export" not in app.cli.commands:
            register_cli(app)

    def setUp(self):
        self.solr_orm.delete(query="*:*")
        open_dataset = Dataset(title="Open dataset", entity_id="open-dataset")
        open_dataset.dataset_link_href = "https://data.example.org/open"
        open_dataset.set_computed_values()
        open_dataset.save()
        controlled_dataset = Dataset(title="Controlled dataset", entity_id="controlled")
        controlled_dataset.set_computed_values()
        controlled_dataset.save()
        self.solr_orm.commit()
        self.settings = patch.dict(app.config, SETTINGS)
        self.settings.start()
        self.addCleanup(self.settings.stop)

    def invoke(self):
        return app.test_cli_runner().invoke(args=["export", "validate", "dcat-ap-lu"])

    def test_every_open_access_record_conforms(self):
        result = self.invoke()
        self.assertEqual(0, result.exit_code, result.output)
        self.assertEqual(
            "DCAT-AP-LU validation of 1 open access datasets: 1 conform, 0 do not.\n",
            result.output,
        )

    def test_reports_the_violations_of_a_record(self):
        dataset_node = URIRef("https://catalogue.example.org/e/dataset/open-dataset")
        graph = Graph()
        graph.add((dataset_node, RDF.type, DCAT.Dataset))
        with patch.object(DCATAPLUExporter, "build_graph", return_value=graph):
            result = self.invoke()
        self.assertEqual(1, result.exit_code, result.output)
        lines = result.output.splitlines()
        self.assertEqual(
            "DCAT-AP-LU validation of 1 open access datasets: 0 conform, 1 do not.",
            lines[0],
        )
        self.assertEqual("Open dataset (open-dataset)", lines[2])
        self.assertIn(
            f"  - Violation: {dataset_node} http://purl.org/dc/terms/title: ",
            "\n".join(lines[3:]),
        )

    def test_reports_a_record_that_cannot_be_built(self):
        with patch.object(
            DCATAPLUExporter, "build_graph", side_effect=ValueError("no title")
        ):
            result = self.invoke()
        self.assertEqual(1, result.exit_code, result.output)
        self.assertIn(
            "Open dataset (open-dataset)\n"
            "  could not be validated: ValueError: no title\n",
            result.output,
        )

    def test_incomplete_settings(self):
        with patch.dict(app.config, {"EXPORT_DCAT_AP_LU_PUBLISHER_URI": None}):
            result = self.invoke()
        self.assertEqual(1, result.exit_code)
        self.assertIn("The EXPORT_DCAT_AP_LU_* settings are incomplete", result.output)

    def test_unknown_model(self):
        result = app.test_cli_runner().invoke(args=["export", "validate", "dats"])
        self.assertEqual(2, result.exit_code)
        self.assertIn("'dats' is not 'dcat-ap-lu'", result.output)
