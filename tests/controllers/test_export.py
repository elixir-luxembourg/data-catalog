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

import json
from unittest.mock import patch

from flask import url_for
from rdflib import Graph

from datacatalog import app
from datacatalog.exporter.export_models import (
    enabled_export_models,
    warn_about_incomplete_export_settings,
)
from datacatalog.models.dataset import Dataset
from datacatalog.models.project import Project
from datacatalog.models.study import Study
from tests.base_test import BaseTest
from tests.exporter.dcat_ap_lu_validation import assert_conforms_to_dcat_ap_lu

DCAT_SETTINGS = {
    "EXPORT_MODELS": ["dats", "dcat-ap-lu"],
    "EXPORT_DCAT_AP_LU_PUBLISHER_URI": "https://publisher.example.org/",
    "EXPORT_DCAT_AP_LU_PUBLISHER_NAME": "Example publisher",
    "EXPORT_DCAT_AP_LU_CONTACT_POINT_EMAIL": "catalogue@example.org",
    "EXPORT_DCAT_AP_LU_LANGUAGE": "ENG",
    "EXPORT_DCAT_AP_LU_THEMES": ["HEAL"],
}


class TestExport(BaseTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.solr_orm = app.config["_solr_orm"]
        cls.solr_orm.delete_fields()
        cls.solr_orm.create_fields()

    def setUp(self):
        app.cache.clear()
        self.solr_orm.delete(query="*:*")
        open_dataset = Dataset(title="Open dataset", entity_id="open-dataset")
        open_dataset.dataset_link_href = "https://data.example.org/open"
        open_dataset.set_computed_values()
        open_dataset.save()
        controlled_dataset = Dataset(title="Controlled dataset", entity_id="controlled")
        controlled_dataset.set_computed_values()
        controlled_dataset.save()
        project = Project(title="Project", entity_id="project-1")
        project.datasets = [open_dataset.id, controlled_dataset.id]
        project.save()
        study = Study(title="Study", entity_id="study-1")
        study.save()
        self.solr_orm.commit()
        self.settings = patch.dict(app.config, DCAT_SETTINGS)
        self.settings.start()
        self.addCleanup(self.settings.stop)
        self.client = app.test_client()

    def export_url(self, entity_name, entity_id, **params):
        with app.test_request_context():
            return url_for(
                "export_entity", entity_name=entity_name, entity_id=entity_id, **params
            )

    def test_dats_export_of_every_entity(self):
        for entity_name, entity_id in [
            ("dataset", "open-dataset"),
            ("dataset", "controlled"),
            ("project", "project-1"),
            ("study", "study-1"),
        ]:
            with self.subTest(entity_name=entity_name, entity_id=entity_id):
                response = self.client.get(
                    self.export_url(entity_name, entity_id, model="dats", format="json")
                )
                self.assert200(response)
                self.assertEqual("application/json", response.mimetype)
                self.assertEqual(
                    f"attachment; filename={entity_id}.dats.json",
                    response.headers["Content-Disposition"],
                )
                json.loads(response.data)

    def test_dats_is_the_default(self):
        response = self.client.get(self.export_url("project", "project-1"))
        self.assert200(response)
        self.assertEqual("application/json", response.mimetype)

    def test_dcat_ap_lu_export_in_every_format(self):
        for format_name, mimetype, extension, rdflib_format in [
            ("turtle", "text/turtle", "ttl", "turtle"),
            ("jsonld", "application/ld+json", "jsonld", "json-ld"),
            ("rdfxml", "application/rdf+xml", "rdf", "xml"),
        ]:
            with self.subTest(format_name):
                response = self.client.get(
                    self.export_url(
                        "dataset",
                        "open-dataset",
                        model="dcat-ap-lu",
                        format=format_name,
                    )
                )
                self.assert200(response)
                self.assertEqual(mimetype, response.mimetype)
                self.assertEqual(
                    f"attachment; filename=open-dataset.dcat-ap-lu.{extension}",
                    response.headers["Content-Disposition"],
                )
                graph = Graph().parse(data=response.data, format=rdflib_format)
                assert_conforms_to_dcat_ap_lu(graph)

    def test_dcat_ap_lu_default_format_is_turtle(self):
        response = self.client.get(
            self.export_url("dataset", "open-dataset", model="dcat-ap-lu")
        )
        self.assert200(response)
        self.assertEqual("text/turtle", response.mimetype)

    def test_plain_dcat_ap_export(self):
        plain_settings = {
            "EXPORT_MODELS": ["dats", "dcat-ap"],
            "EXPORT_DCAT_AP_PUBLISHER_URI": "https://publisher.example.org/",
            "EXPORT_DCAT_AP_PUBLISHER_NAME": "Example publisher",
            "EXPORT_DCAT_AP_CONTACT_POINT_EMAIL": "catalogue@example.org",
        }
        with patch.dict(app.config, plain_settings):
            response = self.client.get(
                self.export_url("dataset", "open-dataset", model="dcat-ap")
            )
            self.assert200(response)
            self.assertEqual("text/turtle", response.mimetype)
            self.assertEqual(
                "attachment; filename=open-dataset.dcat-ap.ttl",
                response.headers["Content-Disposition"],
            )
            assert_conforms_to_dcat_ap_lu(
                Graph().parse(data=response.data, format="turtle")
            )
            html = self.entity_page("dataset", "open-dataset")
        self.assertIn('id="export-model-dcat-ap"', html)
        self.assertIn('href="https://semiceu.github.io/DCAT-AP/"', html)
        self.assertNotIn("dcat-ap-lu", html)
        self.assertNotIn("Luxembourg profile", html)

    def test_unavailable_model_or_format(self):
        for entity_name, entity_id, params in [
            ("dataset", "controlled", {"model": "dcat-ap-lu"}),
            ("project", "project-1", {"model": "dcat-ap-lu"}),
            ("study", "study-1", {"model": "dcat-ap-lu"}),
            ("dataset", "open-dataset", {"model": "unknown"}),
            ("dataset", "open-dataset", {"model": "dats", "format": "turtle"}),
            ("dataset", "open-dataset", {"model": "dcat-ap-lu", "format": "json"}),
        ]:
            with self.subTest(entity_name=entity_name, params=params):
                response = self.client.get(
                    self.export_url(entity_name, entity_id, **params)
                )
                self.assertEqual(400, response.status_code)

    def test_dcat_ap_lu_not_offered_when_not_listed(self):
        with patch.dict(app.config, {"EXPORT_MODELS": ["dats"]}):
            response = self.client.get(
                self.export_url("dataset", "open-dataset", model="dcat-ap-lu")
            )
        self.assertEqual(400, response.status_code)

    def test_dcat_ap_lu_dropped_when_settings_incomplete(self):
        with patch.dict(app.config, {"EXPORT_DCAT_AP_LU_PUBLISHER_URI": None}):
            self.assertEqual(["dats"], [m.name for m in enabled_export_models(app)])
            with self.assertLogs(
                "datacatalog.exporter.export_models", level="WARNING"
            ) as logs:
                warn_about_incomplete_export_settings(app)
        self.assertIn("dcat-ap-lu", logs.output[0])

    def test_unknown_entity_is_not_found(self):
        response = self.client.get(self.export_url("dataset", "missing"))
        self.assertEqual(404, response.status_code)

    def test_former_dats_address_redirects(self):
        response = self.client.get("/e/dataset/open-dataset/export_dats_entity")
        self.assertEqual(301, response.status_code)
        self.assertTrue(
            response.location.endswith(
                "/e/dataset/open-dataset/export?model=dats&format=json"
            )
        )

    def entity_page(self, entity_name, entity_id):
        with app.test_request_context():
            url = url_for(
                "entity_details", entity_name=entity_name, entity_id=entity_id
            )
        response = self.client.get(url)
        self.assert200(response)
        return response.data.decode("utf-8")

    def test_dialog_lists_models_valid_for_the_entity(self):
        html = self.entity_page("dataset", "open-dataset")
        self.assertIn('id="export-modal"', html)
        self.assertIn('id="export-model-dats"', html)
        self.assertIn('id="export-model-dcat-ap-lu"', html)
        self.assertIn('id="export-format-dcat-ap-lu-turtle"', html)
        self.assertIn('id="export-format-dcat-ap-lu-jsonld"', html)
        self.assertIn('id="export-format-dcat-ap-lu-rdfxml"', html)
        self.assertIn('aria-labelledby="export-modal-title"', html)
        self.assertIn('href="https://github.com/datatagsuite"', html)
        self.assertIn('href="https://mindig_lu.gitlab.io/DCAT-AP-LU/"', html)
        for entity_name, entity_id in [
            ("dataset", "controlled"),
            ("project", "project-1"),
            ("study", "study-1"),
        ]:
            with self.subTest(entity_name=entity_name, entity_id=entity_id):
                html = self.entity_page(entity_name, entity_id)
                self.assertIn('id="export-model-dats"', html)
                self.assertNotIn('id="export-model-dcat-ap-lu"', html)

    def test_button_without_javascript_downloads_dats(self):
        html = self.entity_page("dataset", "open-dataset")
        self.assertIn(
            'href="/e/dataset/open-dataset/export?model=dats&amp;format=json"\n'
            '       id="open-export-modal"',
            html,
        )

    def test_no_button_when_export_disabled(self):
        with patch.dict(app.config, {"ALLOW_ENTITY_EXPORT": False}):
            html = self.entity_page("dataset", "open-dataset")
        self.assertNotIn('id="open-export-modal"', html)
