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

from dataclasses import replace
from unittest.mock import patch

from flask_caching.backends import SimpleCache
from rdflib import Graph, URIRef
from rdflib.namespace import DCAT, RDF

from datacatalog import app
from datacatalog.controllers.web_controllers import has_dcat_record
from datacatalog.exporter.export_models import EXPORT_MODELS
from datacatalog.models.dataset import Dataset
from datacatalog.models.project import Project
from datacatalog.models.study import Study
from tests.base_test import BaseTest
from tests.controllers.test_export import DCAT_SETTINGS
from tests.exporter.dcat_ap_lu_validation import assert_conforms_to_dcat_ap_lu

BROWSER_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
    "image/webp,*/*;q=0.8"
)
RDF_TYPES = [
    ("text/turtle", "turtle"),
    ("application/ld+json", "json-ld"),
    ("application/rdf+xml", "xml"),
]
OPEN_DATASET_PAGE = "/e/dataset/open-dataset"
PAGE_URL = "http://localhost" + OPEN_DATASET_PAGE


class TestContentNegotiation(BaseTest):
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
        open_dataset.slugs = ["open-dataset-slug"]
        open_dataset.set_computed_values()
        open_dataset.save()
        controlled_dataset = Dataset(title="Controlled dataset", entity_id="controlled")
        controlled_dataset.set_computed_values()
        controlled_dataset.save()
        Project(title="Project", entity_id="project-1").save()
        Study(title="Study", entity_id="study-1").save()
        self.solr_orm.commit()
        self.settings = patch.dict(app.config, DCAT_SETTINGS)
        self.settings.start()
        self.addCleanup(self.settings.stop)
        self.client = app.test_client()

    def get(self, path, accept=None):
        headers = {"Accept": accept} if accept is not None else {}
        return self.client.get(path, headers=headers)

    def assert_html(self, response):
        self.assert200(response)
        self.assertEqual("text/html", response.mimetype)

    def test_rdf_types_return_the_dcat_record(self):
        for mimetype, rdflib_format in RDF_TYPES:
            with self.subTest(mimetype):
                response = self.get(OPEN_DATASET_PAGE, accept=mimetype)
                self.assert200(response)
                self.assertEqual(mimetype, response.mimetype)
                self.assertNotIn("Content-Disposition", response.headers)
                self.assertIn("Accept", response.vary)
                graph = Graph().parse(data=response.data, format=rdflib_format)
                assert_conforms_to_dcat_ap_lu(graph)
                datasets = list(graph.subjects(RDF.type, DCAT.Dataset))
                self.assertEqual([URIRef(PAGE_URL + "#dataset")], datasets)
                # the dataset's IRI resolves to the address that answered
                self.assertEqual(PAGE_URL, str(datasets[0]).split("#")[0])

    def test_rdf_preferred_over_html(self):
        response = self.get(OPEN_DATASET_PAGE, accept="text/turtle, text/html;q=0.5")
        self.assertEqual("text/turtle", response.mimetype)

    def test_browsers_and_other_clients_get_html(self):
        for accept in [None, BROWSER_ACCEPT, "*/*", "application/json"]:
            with self.subTest(accept=accept):
                response = self.get(OPEN_DATASET_PAGE, accept=accept)
                self.assert_html(response)
                self.assertIn("Accept", response.vary)

    def test_page_advertises_the_rdf_record(self):
        html = self.get(OPEN_DATASET_PAGE).data.decode("utf-8")
        for mimetype, _ in RDF_TYPES:
            self.assertIn(
                f'<link rel="alternate" type="{mimetype}" href="{PAGE_URL}"', html
            )
        self.assertIn('id="rdf-record"', html)
        self.assertIn(f'curl -H "Accept: text/turtle" {PAGE_URL}</code>', html)
        self.assertIn('aria-label="Copy the command"', html)
        self.assertIn('aria-live="polite"', html)
        # downloading the record is left to the "Export record metadata" dialog
        self.assertNotIn("Download the record as a file", html)

    def test_not_acceptable_without_a_dcat_record(self):
        cases = [
            ("controlled dataset", "/e/dataset/controlled", DCAT_SETTINGS),
            (
                "model not enabled",
                OPEN_DATASET_PAGE,
                {**DCAT_SETTINGS, "EXPORT_MODELS": ["dats"]},
            ),
        ]
        for label, path, settings in cases:
            with self.subTest(label), patch.dict(app.config, settings):
                response = self.get(path, accept="text/turtle")
                self.assertEqual(406, response.status_code)
                self.assertIn("Accept", response.vary)
                self.assertIn("http://localhost" + path, response.data.decode())
                html = self.get(path).data.decode("utf-8")
                self.assertNotIn('rel="alternate" type="text/turtle"', html)
                self.assertNotIn('id="rdf-record"', html)

    def test_plain_dcat_ap_when_only_it_is_configured(self):
        plain_settings = {
            "EXPORT_MODELS": ["dats", "dcat-ap"],
            "EXPORT_DCAT_AP_PUBLISHER_URI": "https://publisher.example.org/",
            "EXPORT_DCAT_AP_PUBLISHER_NAME": "Example publisher",
            "EXPORT_DCAT_AP_CONTACT_POINT_EMAIL": "catalogue@example.org",
        }
        with patch.dict(app.config, plain_settings):
            response = self.get(OPEN_DATASET_PAGE, accept="text/turtle")
            html = self.get(OPEN_DATASET_PAGE).data.decode("utf-8")
        self.assert200(response)
        self.assertEqual("text/turtle", response.mimetype)
        self.assertIn("RDF (DCAT-AP)", html)

    def test_slug_redirects_to_the_negotiating_address(self):
        response = self.get("/r/dataset/open-dataset-slug", accept="text/turtle")
        self.assertEqual(301, response.status_code)
        self.assertTrue(response.location.endswith(OPEN_DATASET_PAGE))

    def test_studies_and_projects_ignore_the_accept_header(self):
        for path in ["/e/study/study-1", "/e/project/project-1"]:
            with self.subTest(path):
                response = self.get(path, accept="text/turtle")
                self.assert_html(response)
                self.assertNotIn("Accept", response.vary)

    def test_negotiating_types_follow_the_dcat_models(self):
        self.assertTrue(has_dcat_record("dataset"))
        self.assertFalse(has_dcat_record("study"))
        study_model = replace(
            EXPORT_MODELS["dcat-ap"], entity_names=("dataset", "study")
        )
        with patch.dict(EXPORT_MODELS, {"dcat-ap": study_model}):
            self.assertTrue(has_dcat_record("study"))

    def test_cache_keeps_html_and_rdf_apart(self):
        # the test settings disable the cache: use a real one for this test
        cache_backends = app.extensions["cache"]
        with patch.dict(cache_backends, {app.cache: SimpleCache()}):
            html = self.get(OPEN_DATASET_PAGE, accept=BROWSER_ACCEPT)
            turtle = self.get(OPEN_DATASET_PAGE, accept="text/turtle")
            jsonld = self.get(OPEN_DATASET_PAGE, accept="application/ld+json")
            html_again = self.get(OPEN_DATASET_PAGE)
        self.assert_html(html)
        self.assertEqual("text/turtle", turtle.mimetype)
        self.assertEqual("application/ld+json", jsonld.mimetype)
        self.assert_html(html_again)
        self.assertIn("Accept", html_again.vary)
        self.assertEqual(html.data, html_again.data)
