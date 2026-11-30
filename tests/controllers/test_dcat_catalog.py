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

import time
from datetime import datetime, timedelta
from unittest.mock import patch

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCAT, DCTERMS, FOAF, RDF, SKOS, XSD
from werkzeug.http import http_date

from datacatalog import app
from datacatalog.controllers.sitemap_generator import generate_sitemap
from datacatalog.exporter.dcat_ap_lu_catalog import (
    read_catalog_content,
    warn_about_incomplete_catalog_settings,
)
from datacatalog.models.dataset import Dataset
from datacatalog.models.project import Project
from datacatalog.models.study import Study
from tests.base_test import BaseTest
from tests.exporter.dcat_ap_lu_validation import assert_conforms_to_dcat_ap_lu

RECORD_SETTINGS = {
    "EXPORT_MODELS": ["dats", "dcat-ap-lu"],
    "EXPORT_DCAT_AP_LU_PUBLISHER_URI": "https://publisher.example.org/",
    "EXPORT_DCAT_AP_LU_PUBLISHER_NAME": "Example publisher",
    "EXPORT_DCAT_AP_LU_CONTACT_POINT_EMAIL": "catalogue@example.org",
    "EXPORT_DCAT_AP_LU_CONTACT_POINT_NAME": None,
    "EXPORT_DCAT_AP_LU_LANGUAGE": "ENG",
    "EXPORT_DCAT_AP_LU_THEMES": ["HEAL"],
    "EXPORT_DCAT_AP_LU_LICENSE": None,
}
CATALOG_SETTINGS = dict(
    RECORD_SETTINGS,
    EXPORT_DCAT_AP_LU_CATALOG_TITLE="Example catalogue",
    EXPORT_DCAT_AP_LU_CATALOG_DESCRIPTION="Open datasets of the example catalogue",
    EXPORT_DCAT_AP_LU_CATALOG_HOMEPAGE=None,
)
# the same catalogue from the plain DCAT-AP settings only
DCAT_AP_SETTINGS = {
    name.replace("EXPORT_DCAT_AP_LU_", "EXPORT_DCAT_AP_"): value
    for name, value in CATALOG_SETTINGS.items()
}
DCAT_AP_SETTINGS["EXPORT_MODELS"] = ["dats", "dcat-ap"]
FORMATS = [
    ("turtle", "text/turtle", "turtle"),
    ("jsonld", "application/ld+json", "json-ld"),
    ("rdfxml", "application/rdf+xml", "xml"),
]
EU = "http://publications.europa.eu/resource/authority/"


class TestDCATCatalog(BaseTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.solr_orm = app.config["_solr_orm"]
        cls.solr_orm.delete_fields()
        cls.solr_orm.create_fields()

    def setUp(self):
        app.cache.clear()
        self.solr_orm.delete(query="*:*")
        direct = Dataset(title="Direct dataset", entity_id="direct")
        direct.description = "Linked to a project directly"
        direct.dataset_link_href = "https://data.example.org/direct"
        direct.dataset_modified = datetime(2022, 5, 6)
        direct.set_computed_values()
        direct.save()
        through_study = Dataset(title="Study dataset", entity_id="through-study")
        through_study.dataset_link_href = "https://data.example.org/study"
        through_study.disease = ["Parkinson's disease"]
        through_study.dataset_modified = datetime(2023, 7, 8)
        through_study.set_computed_values()
        through_study.save()
        controlled = Dataset(title="Controlled dataset", entity_id="controlled")
        controlled.set_computed_values()
        controlled.save()
        study = Study(title="Study", entity_id="study-1")
        study.datasets = [through_study.id]
        study.save()
        project = Project(title="Project", entity_id="project-1")
        project.keywords = ["Neurodegeneration"]
        project.datasets = [direct.id, controlled.id]
        project.studies = [study.id]
        project.save()
        self.solr_orm.commit()
        self.settings = patch.dict(app.config, CATALOG_SETTINGS)
        self.settings.start()
        self.addCleanup(self.settings.stop)
        self.client = app.test_client()

    def get_catalog(self, **kwargs):
        return self.client.get("/dcat", **kwargs)

    def catalog_graph(self, response, rdflib_format="turtle"):
        self.assert200(response)
        return Graph().parse(data=response.data, format=rdflib_format)

    @staticmethod
    def catalog_node():
        return URIRef("http://localhost/dcat#catalog")

    @staticmethod
    def dataset_node(dataset_id):
        return URIRef(f"http://localhost/e/dataset/{dataset_id}#dataset")

    def test_not_found_without_the_model(self):
        with patch.dict(app.config, {"EXPORT_MODELS": ["dats"]}):
            self.assertEqual(404, self.get_catalog().status_code)

    def test_not_found_when_record_settings_incomplete(self):
        with patch.dict(app.config, {"EXPORT_DCAT_AP_LU_PUBLISHER_URI": None}):
            self.assertEqual(404, self.get_catalog().status_code)

    def test_not_found_without_catalog_settings(self):
        for name in [
            "EXPORT_DCAT_AP_LU_CATALOG_TITLE",
            "EXPORT_DCAT_AP_LU_CATALOG_DESCRIPTION",
        ]:
            with self.subTest(name), patch.dict(app.config, {name: None}):
                self.assertEqual(404, self.get_catalog().status_code)
                with self.assertLogs(
                    "datacatalog.exporter.dcat_ap_lu_catalog", level="WARNING"
                ) as logs:
                    warn_about_incomplete_catalog_settings(app)
                self.assertIn(name, logs.output[0])

    def test_no_warning_when_the_model_is_not_listed(self):
        with patch.dict(
            app.config,
            {"EXPORT_MODELS": ["dats"], "EXPORT_DCAT_AP_LU_CATALOG_TITLE": None},
        ):
            with self.assertNoLogs(
                "datacatalog.exporter.dcat_ap_lu_catalog", level="WARNING"
            ):
                warn_about_incomplete_catalog_settings(app)

    def test_format_from_accept_header(self):
        for _, mimetype, rdflib_format in FORMATS:
            with self.subTest(mimetype):
                response = self.get_catalog(headers={"Accept": mimetype})
                self.assertEqual(mimetype, response.mimetype)
                self.catalog_graph(response, rdflib_format)
                self.assertIn("Accept", response.headers["Vary"])
                self.assertNotIn("Content-Disposition", response.headers)

    def test_format_parameter_takes_precedence(self):
        for format_name, mimetype, rdflib_format in FORMATS:
            with self.subTest(format_name):
                response = self.client.get(
                    f"/dcat?format={format_name}",
                    headers={"Accept": "application/rdf+xml;q=1, text/turtle;q=0.5"},
                )
                self.assertEqual(mimetype, response.mimetype)
                self.catalog_graph(response, rdflib_format)

    def test_turtle_by_default(self):
        for headers in [{}, {"Accept": "*/*"}, {"Accept": "text/html"}]:
            with self.subTest(headers=headers):
                response = self.get_catalog(headers=headers)
                self.assertEqual("text/turtle", response.mimetype)

    def test_unknown_format(self):
        self.assertEqual(400, self.client.get("/dcat?format=json").status_code)

    def test_catalog_properties(self):
        graph = self.catalog_graph(self.get_catalog())
        catalog = self.catalog_node()
        self.assertIn((catalog, RDF.type, DCAT.Catalog), graph)
        self.assertEqual(
            Literal("Example catalogue", lang="en"),
            graph.value(catalog, DCTERMS.title),
        )
        self.assertEqual(
            Literal("Open datasets of the example catalogue", lang="en"),
            graph.value(catalog, DCTERMS.description),
        )
        publisher = URIRef("https://publisher.example.org/")
        self.assertEqual(publisher, graph.value(catalog, DCTERMS.publisher))
        self.assertIn((publisher, RDF.type, FOAF.Agent), graph)
        self.assertEqual(
            URIRef("http://localhost/"), graph.value(catalog, FOAF.homepage)
        )
        self.assertEqual(
            URIRef(EU + "language/ENG"), graph.value(catalog, DCTERMS.language)
        )
        scheme = URIRef(EU + "data-theme")
        self.assertEqual(scheme, graph.value(catalog, DCAT.themeTaxonomy))
        self.assertIn((scheme, RDF.type, SKOS.ConceptScheme), graph)
        self.assertEqual(
            Literal("2023-07-08", datatype=XSD.date),
            graph.value(catalog, DCTERMS.modified),
        )

    def test_homepage_setting(self):
        with patch.dict(
            app.config,
            {"EXPORT_DCAT_AP_LU_CATALOG_HOMEPAGE": "https://catalogue.example.org/"},
        ):
            graph = self.catalog_graph(self.get_catalog())
        self.assertEqual(
            URIRef("https://catalogue.example.org/"),
            graph.value(self.catalog_node(), FOAF.homepage),
        )

    def test_lists_open_datasets_only(self):
        graph = self.catalog_graph(self.get_catalog())
        self.assertEqual(
            {self.dataset_node("direct"), self.dataset_node("through-study")},
            set(graph.objects(self.catalog_node(), DCAT.dataset)),
        )
        self.assertEqual(
            {self.dataset_node("direct"), self.dataset_node("through-study")},
            set(graph.subjects(RDF.type, DCAT.Dataset)),
        )

    def test_datasets_mapped_as_in_the_record_export(self):
        graph = self.catalog_graph(self.get_catalog())
        direct = self.dataset_node("direct")
        self.assertEqual(
            Literal("Direct dataset", lang="en"), graph.value(direct, DCTERMS.title)
        )
        self.assertIsNotNone(graph.value(direct, DCAT.distribution))
        self.assertEqual(
            {Literal("Neurodegeneration", lang="en")},
            set(graph.objects(direct, DCAT.keyword)),
        )
        # project keywords reach a dataset through its study
        self.assertEqual(
            {
                Literal("Neurodegeneration", lang="en"),
                Literal("Parkinson's disease", lang="en"),
            },
            set(graph.objects(self.dataset_node("through-study"), DCAT.keyword)),
        )

    def test_conforms_in_every_format(self):
        for format_name, _, rdflib_format in FORMATS:
            with self.subTest(format_name):
                response = self.client.get(f"/dcat?format={format_name}")
                assert_conforms_to_dcat_ap_lu(
                    self.catalog_graph(response, rdflib_format)
                )

    def test_conforms_with_minimal_settings(self):
        with patch.dict(
            app.config,
            {"EXPORT_DCAT_AP_LU_LANGUAGE": None, "EXPORT_DCAT_AP_LU_THEMES": None},
        ):
            graph = self.catalog_graph(self.get_catalog())
        self.assertIsNone(graph.value(self.catalog_node(), DCAT.themeTaxonomy))
        self.assertIsNone(graph.value(self.catalog_node(), DCTERMS.language))
        assert_conforms_to_dcat_ap_lu(graph)

    def test_empty_catalog_conforms(self):
        self.solr_orm.delete(query="*:*")
        self.solr_orm.commit()
        response = self.get_catalog()
        self.assertNotIn("Last-Modified", response.headers)
        graph = self.catalog_graph(response)
        self.assertIsNone(graph.value(self.catalog_node(), DCAT.dataset))
        assert_conforms_to_dcat_ap_lu(graph)

    def test_not_modified_since_last_change(self):
        response = self.get_catalog()
        last_modified = response.headers["Last-Modified"]
        self.assertEqual(
            read_catalog_content().last_modified.replace(microsecond=0),
            response.last_modified,
        )
        changed = response.last_modified
        response = self.get_catalog(headers={"If-Modified-Since": last_modified})
        self.assertEqual(304, response.status_code)
        self.assertEqual(b"", response.data)
        later = http_date(changed + timedelta(days=1))
        response = self.get_catalog(headers={"If-Modified-Since": later})
        self.assertEqual(304, response.status_code)
        earlier = http_date(changed - timedelta(seconds=1))
        self.assert200(self.get_catalog(headers={"If-Modified-Since": earlier}))

    def test_modified_again_after_a_change(self):
        since = self.get_catalog().headers["Last-Modified"]
        time.sleep(1.1)
        project = Project.query.get("project-1")
        project.keywords = ["Neurology"]
        project.modified = datetime.now()
        project.save()
        self.solr_orm.commit()
        response = self.get_catalog(headers={"If-Modified-Since": since})
        self.assert200(response)

    def test_not_in_sitemap(self):
        self.assertNotIn("/dcat<", generate_sitemap())

    def test_advertised_in_head_and_about_page(self):
        home = self.client.get("/about").data.decode("utf-8")
        self.assertIn(
            '<link rel="alternate" type="text/turtle" href="/dcat" '
            'title="DCAT-AP-LU catalogue" />',
            home,
        )
        self.assertIn('id="dcat-catalog-heading"', home)
        app.cache.clear()
        with patch.dict(app.config, {"EXPORT_DCAT_AP_LU_CATALOG_TITLE": None}):
            about = self.client.get("/about").data.decode("utf-8")
        self.assertNotIn('rel="alternate" type="text/turtle"', about)
        self.assertNotIn('id="dcat-catalog-heading"', about)

    def test_plain_dcat_ap_settings(self):
        with patch.dict(app.config, DCAT_AP_SETTINGS):
            graph = self.catalog_graph(self.get_catalog())
        catalog = self.catalog_node()
        self.assertEqual(
            Literal("Example catalogue", lang="en"),
            graph.value(catalog, DCTERMS.title),
        )
        self.assertEqual(
            URIRef("https://publisher.example.org/"),
            graph.value(catalog, DCTERMS.publisher),
        )
        self.assertIn((catalog, DCAT.dataset, self.dataset_node("direct")), graph)
        assert_conforms_to_dcat_ap_lu(graph)

    def test_plain_dcat_ap_not_found_without_its_catalog_settings(self):
        with patch.dict(
            app.config,
            dict(DCAT_AP_SETTINGS, EXPORT_DCAT_AP_CATALOG_TITLE=None),
        ):
            self.assertEqual(404, self.get_catalog().status_code)
            with self.assertLogs(
                "datacatalog.exporter.dcat_ap_lu_catalog", level="WARNING"
            ) as logs:
                warn_about_incomplete_catalog_settings(app)
        self.assertIn("DCAT-AP catalogue", logs.output[0])
        self.assertIn("EXPORT_DCAT_AP_CATALOG_TITLE", logs.output[0])

    def test_dcat_ap_lu_preferred_when_both_are_offered(self):
        settings = dict(DCAT_AP_SETTINGS, EXPORT_DCAT_AP_CATALOG_TITLE="Plain")
        settings.update(CATALOG_SETTINGS)
        settings["EXPORT_MODELS"] = ["dats", "dcat-ap", "dcat-ap-lu"]
        with patch.dict(app.config, settings):
            graph = self.catalog_graph(self.get_catalog())
            with self.assertNoLogs(
                "datacatalog.exporter.dcat_ap_lu_catalog", level="WARNING"
            ):
                warn_about_incomplete_catalog_settings(app)
        self.assertEqual(
            Literal("Example catalogue", lang="en"),
            graph.value(self.catalog_node(), DCTERMS.title),
        )

    def test_plain_dcat_ap_advertised_as_such(self):
        with patch.dict(app.config, DCAT_AP_SETTINGS):
            about = self.client.get("/about").data.decode("utf-8")
        self.assertIn('title="DCAT-AP catalogue"', about)
        self.assertIn(">DCAT-AP catalogue</a>", about)
        self.assertIn("data.europa.eu", about)
        self.assertNotIn("DCAT-AP-LU", about)
