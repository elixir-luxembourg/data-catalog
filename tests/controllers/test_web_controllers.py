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

import base64
import html
import json
import os
import re
import shutil
import tempfile
from datetime import datetime
from io import BytesIO
from os import path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import quote, quote_plus

import jinja2
import requests_mock
from flask import render_template, url_for
from solrorm import FacetRange, Range

import datacatalog
from datacatalog import app
from datacatalog.acces_handler.access_handler import Application, ApplicationState
from datacatalog.connector.dats_connector import DATSConnector
from datacatalog.connector.geostudies_connector import GEOStudiesConnector
from datacatalog.connector.json_connector import JSONConnector
from datacatalog.controllers.web_controllers import (
    authentication_errors,
    csrf_error,
    get_entity,
    make_key,
    page_not_found,
)
from datacatalog.exceptions import AuthenticationException
from datacatalog.importer.entities_importer import EntitiesImporter
from datacatalog.models.dataset import Dataset
from datacatalog.models.project import Project
from datacatalog.models.study import Study
from datacatalog.models.user import User
from datacatalog.settings import TestConfig
from tests.base_test import BaseTest, get_clean_html_body, get_resource_path

__author__ = "Nirmeen Sallam"

REMS_URL = getattr(TestConfig, "REMS_URL", "http://rems-mock-host")
REMS_API_USER = getattr(TestConfig, "REMS_API_USER", "test-api-user")
REMS_API_KEY = getattr(TestConfig, "REMS_API_KEY", "test-api-key")
REMS_WORKFLOW_ID = getattr(TestConfig, "REMS_WORKFLOW_ID", 3)
REMS_ORGANIZATION_ID = getattr(
    TestConfig, "REMS_ORGANIZATION_ID", "89fca267-693e-41e1-830b-b4e6326c1dd0"
)
REMS_LICENSES = getattr(TestConfig, "REMS_LICENSES", [1, 2])
REMS_VERIFY_SSL = False


def facet_rows(fragment):
    """
    The facet rows of a piece of the search page: link, label, count and
    whether the value is selected.
    """
    return [
        (
            html.unescape(re.sub(r"\s+", "", href)),
            html.unescape(label),
            int(count),
            'data-lucide="check"' in box,
        )
        for href, box, label, count in re.findall(
            r'<a href="([^"]*)"\s*class="group[^"]*">(.*?)'
            r'title="([^"]*)">.*?tabular-nums[^>]*>(\d+)</span>',
            fragment,
            re.S,
        )
    ]


class TestWebControllers(BaseTest):
    connector = [
        JSONConnector(os.path.join(get_resource_path("records.json")), Dataset),
        GEOStudiesConnector(get_resource_path("geo_studies_test"), Study),
        DATSConnector(get_resource_path("imi_projects_test"), Project),
    ]
    entities_importer = EntitiesImporter(connector)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.solr_orm = app.config["_solr_orm"]
        cls.solr_orm.delete_fields()
        cls.solr_orm.create_fields()

    def setUp(self):
        self.solr_orm.delete(query="*:*")
        self.entities_importer.import_all()
        self.dataset_length = len(list(Dataset.query.all()))
        self.project_length = len(list(Project.query.all()))
        self.study_length = len(list(Study.query.all()))

    def test_make_key(self):
        self.assertIsNotNone(make_key())

    def test_csrf_error(self):
        response = csrf_error("CSRF validation failed.")
        self.assertIn("Error 400 - CSRF validation failed.", response[0])

    def test_authentication_errors(self):
        response = authentication_errors(AuthenticationException("Invalid Credentials"))
        self.assertIn("Invalid Credentials", response[0])

    def test_page_not_found(self):
        response = page_not_found(Exception("Page not found"))
        self.assertIn("Page not found", response[0])

    def test_entities_search(self):
        with self.client as client:
            entities = client.get("/datasets")
            self.assertIn(
                f"{self.dataset_length} datasets found",
                get_clean_html_body(entities),
            )

    def test_home(self):
        with self.client as client:
            landing_page = client.get("/")
            self.assertEqual(landing_page.status_code, 200)
            landing_cleantext = get_clean_html_body(landing_page)
            self.assertIn("Data Catalogue - Home", landing_cleantext)
            self.assertIn(f"Datasets {self.dataset_length}", landing_cleantext)
            self.assertIn(f"Projects {self.project_length}", landing_cleantext)
            self.assertIn(f"Studies {self.study_length}", landing_cleantext)

    def test_no_landing(self):
        with app.app_context():
            app.config["NO_LANDING"] = True
        with self.client as client:
            landing_page = client.get("/")
        landing_cleantext = get_clean_html_body(landing_page)
        self.assertIn("Data Catalogue - Home", landing_page.data.decode("utf-8"))
        self.assertIn(
            f"{self.dataset_length} datasets found",
            landing_cleantext,
        )

    def test_search(self):
        with self.client as client:
            search_result = client.get("/search")
            search_result_clean_text = get_clean_html_body(search_result)
            self.assertIn("Data Catalogue - Home", search_result.data.decode("utf-8"))
            self.assertIn(
                f"{self.dataset_length} datasets found",
                search_result_clean_text,
            )

    def test_search_query_sort_order(self):
        with self.client as client:
            search_result_desc = client.get("/search?query=med&sort_by=&order=desc")
            search_result_asc = client.get("/search?query=med&sort_by=&order=asc")
            self.assertIn(
                "Data Catalogue - Home", search_result_desc.data.decode("utf-8")
            )
            self.assertIn("search-results", search_result_desc.data.decode("utf-8"))
            self.assertIn("search-results", search_result_asc.data.decode("utf-8"))

    def listed_entity_ids(self, response, entity_name):
        """The ids of the entities a search page lists, in order"""
        links = re.findall(
            rf'href="/e/{entity_name}/([^"#/]+)"', response.data.decode("utf-8")
        )
        return list(dict.fromkeys(links))

    def test_search_by_id_lists_that_entity_first(self):
        # searching an entity id lists that entity first, although the fuzzy
        # text query doesn't look at ids
        for entity_class in (Dataset, Project, Study):
            entity_name = entity_class.__name__.lower()
            searched = list(entity_class.query.all())[-1]
            with self.client as client:
                response = client.get(f"/{entity_name}s?query={searched.id}")
            self.assert200(response)
            self.assertEqual(
                searched.id,
                self.listed_entity_ids(response, entity_name)[0],
                entity_name,
            )

    def test_search_by_former_id_lists_that_entity_first(self):
        # a former id (e.g. of a Daisy dataset) finds the entity as well
        searched = list(Dataset.query.all())[-1]
        searched.former_ids = ["former-dataset-id-74"]
        searched.save()
        self.solr_orm.commit()
        with self.client as client:
            response = client.get("/datasets?query=former-dataset-id-74")
        self.assert200(response)
        self.assertEqual(searched.id, self.listed_entity_ids(response, "dataset")[0])

    def test_search_by_text_is_not_changed_by_id_match(self):
        # the id clauses leave the results of a text search unchanged
        query = "disease"
        expected = Dataset.query.search(
            query, sort="", sort_order="desc", fuzzy=True, fq=["type:dataset"]
        )
        expected_ids = [dataset.id for dataset in expected.entities][:20]
        self.assertTrue(expected_ids)
        with self.client as client:
            response = client.get(f"/datasets?query={query}")
        self.assertEqual(expected_ids, self.listed_entity_ids(response, "dataset"))

    def test_entity_details(self):
        datasets = list(Dataset.query.all())
        with self.client as client:
            entity = client.get(
                url_for(
                    "entity_details",
                    entity_name="dataset",
                    entity_id=datasets[0].id,
                )
            )
        entity_clean_text = get_clean_html_body(entity)
        self.assertIn(datasets[0].title, entity_clean_text)

    def test_entity_details_citation_of_the_record(self):
        dataset = Dataset(title="Cited dataset", entity_id="cited-dataset")
        dataset.version = "2"
        dataset.use_conditions = [
            {
                "use_condition_note": "Use for research only",
                "use_class": "RS",
                "use_class_label": "Research",
                "use_condition_rule": "PERMISSION",
                "use_class_note": "",
            }
        ]
        dataset.save()
        self.solr_orm.commit()
        with self.client as client:
            response = client.get(
                url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
            )
        self.assert200(response)
        html = response.data.decode("utf-8")
        clean_text = get_clean_html_body(response)
        self.assertIn("Cite this record", clean_text)
        self.assertNotIn("Cite this dataset", clean_text)
        self.assertIn(
            "To cite this catalogue record, use the following citation:", clean_text
        )
        record_url = url_for(
            "entity_details",
            entity_name="dataset",
            entity_id=dataset.id,
            _external=True,
        )
        self.assertIn(
            f">Cited dataset</i> ({dataset.id}) [Dataset record]. {record_url}", html
        )
        citation = re.search(
            r'<blockquote id="citation-text"[^>]*>(.*?)</blockquote>', html, re.S
        ).group(1)
        self.assertTrue(citation.strip().startswith("ELIXIR Luxembourg. ("))
        self.assertNotIn("[Data set]", html)
        self.assertIn('href="#use-conditions-fields"', html)
        self.assertIn('id="use-conditions-fields"', html)

    def test_entity_details_citation_replaced_by_a_plugin(self):
        dataset = Dataset(title="Plugin cited dataset", entity_id="plugin-cited")
        dataset.save()
        self.solr_orm.commit()
        plugin_templates = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, plugin_templates)
        with open(path.join(plugin_templates, "dataset_citation.html"), "w") as f:
            f.write("Plugin Consortium. {{ dataset.title }}.")
        original_loader = app.jinja_loader
        app.jinja_loader = jinja2.ChoiceLoader(
            [jinja2.FileSystemLoader(plugin_templates), original_loader]
        )
        self.addCleanup(app.jinja_env.cache.clear)
        self.addCleanup(setattr, app, "jinja_loader", original_loader)
        with self.client as client:
            response = client.get(
                url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
            )
        self.assert200(response)
        citation = re.search(
            r'<blockquote id="citation-text"[^>]*>(.*?)</blockquote>',
            response.data.decode("utf-8"),
            re.S,
        ).group(1)
        self.assertEqual("Plugin Consortium. Plugin cited dataset.", citation.strip())

    def facet_sidebar(self, response):
        """
        The desktop copy of the search page's facets: headings and rows.
        """
        self.assert200(response)
        page = response.data.decode("utf-8")
        aside = re.search(r"<aside.*?</aside>", page, re.S).group(0)
        desktop = aside.split('<div class="hidden lg:block">', 1)[1]
        headings = re.findall(r"<h3[^>]*>\s*(.*?)\s*</h3>", desktop, re.S)
        rows = facet_rows(desktop)
        return desktop, headings, rows

    def expected_facets(self, entity_name):
        """
        The facets of an unfiltered search page, from solr: label and
        (value, count) pairs of each facet with a non-zero count.
        """
        entity_class = app.config["entities"][entity_name]
        searcher = entity_class.query
        facets = searcher.get_facets(app.config["FACETS_ORDER"][entity_name])
        results = searcher.search(
            "", rows=0, facets=facets.values(), fq=["type:" + entity_name]
        )
        expected = []
        for facet in facets.values():
            field = results.facets["facet_fields"][facet.field_name]
            pairs = [
                (field[i], field[i + 1])
                for i in range(0, min(len(field), 20), 2)
                if field[i + 1] != 0
            ]
            if pairs:
                expected.append((facet.label, facet.field_name, pairs))
        return expected

    def test_entities_search_facets_unchanged_without_plugin_template(self):
        for entity_name in ["dataset", "study", "project"]:
            with self.subTest(entity_name=entity_name):
                expected = self.expected_facets(entity_name)
                self.assertTrue(expected)
                with self.client as client:
                    response = client.get(
                        url_for("entities_search", entity_name=entity_name)
                    )
                _, headings, rows = self.facet_sidebar(response)
                self.assertEqual([label for label, _, _ in expected], headings)
                expected_rows = [
                    (field_name, value, count)
                    for _, field_name, pairs in expected
                    for value, count in pairs
                ]
                self.assertEqual(len(expected_rows), len(rows))
                for (field_name, value, count), row in zip(
                    expected_rows, rows, strict=True
                ):
                    href, label, row_count, selected = row
                    self.assertEqual(
                        (value, count, False), (label, row_count, selected)
                    )
                    self.assertTrue(href.startswith(f"/{entity_name}s?"))
                    self.assertTrue(
                        href.endswith(f"&{field_name}={quote_plus(value)}")
                        or href.endswith(f"&{field_name}={quote(value)}"),
                        href,
                    )

    def test_entities_search_selected_facet_value(self):
        _, field_name, pairs = self.expected_facets("dataset")[0]
        value = pairs[0][0]
        with self.client as client:
            response = client.get(
                url_for("entities_search", entity_name="dataset", **{field_name: value})
            )
        _, _, rows = self.facet_sidebar(response)
        selected = [row for row in rows if row[3]]
        self.assertEqual(1, len(selected))
        href, label, _, _ = selected[0]
        self.assertEqual(value, label)
        # the link of a selected value removes it
        self.assertNotIn(f"{field_name}=", href)
        # every other row keeps the selected value in its link
        for other_href, _, _, is_selected in rows:
            if not is_selected:
                self.assertIn(f"&{field_name}=", other_href)

    def test_search_facet_default_renders_range_facet(self):
        facet = FacetRange(
            "fair_score_overall_pre", "FAIR score", Range(0, 100, 50, "after")
        )
        facet.set_values(["[50 TO 100]"])
        results = SimpleNamespace(
            facets={
                "facet_ranges": {
                    "fair_score_overall_pre": {"counts": ["0", 3, "50", 2], "after": 0}
                }
            }
        )
        with app.test_request_context("/datasets"):
            fragment = render_template(
                "search_facet_default.html",
                facet=facet,
                facets=[facet],
                results=results,
                query="",
                selected_sort="dataset_title",
                sort_order="asc",
                no_default=[],
                search_controller="entities_search",
                entity_name="dataset",
            )
        self.assertIn("FAIR score", fragment)
        rows = [
            (label.split()[0], label.split()[-1], count, selected)
            for _, label, count, selected in facet_rows(fragment)
        ]
        # one row per interval with a count or selected, none after the end
        self.assertEqual(
            [("0", "50", 3, False), ("50", "100", 2, True)],
            rows,
        )

    def plugin_facet_templates(self, templates):
        plugin_templates = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, plugin_templates)
        for name, content in templates.items():
            with open(path.join(plugin_templates, name), "w") as f:
                f.write(content)
        original_loader = app.jinja_loader
        app.jinja_loader = jinja2.ChoiceLoader(
            [jinja2.FileSystemLoader(plugin_templates), original_loader]
        )
        self.addCleanup(app.jinja_env.cache.clear)
        self.addCleanup(setattr, app, "jinja_loader", original_loader)

    def test_entities_search_facet_replaced_by_a_plugin(self):
        expected = self.expected_facets("dataset")
        label, field_name, _ = expected[0]
        self.plugin_facet_templates(
            {
                f"search_facet_{field_name}.html": (
                    "{% from '_search_facets.html' import facet_row, facet_group with context %}"
                    "{% call facet_group(facet) %}"
                    "{{ facet_row('/plugin', false, 'Plugin ' ~ entity_name ~ ' '"
                    " ~ search_controller ~ ' ' ~ facets | length, 7) }}"
                    "{% endcall %}"
                ),
            }
        )
        with self.client as client:
            response = client.get(url_for("entities_search", entity_name="dataset"))
        _, headings, rows = self.facet_sidebar(response)
        self.assertEqual([facet_label for facet_label, _, _ in expected], headings)
        plugin_rows = [row for row in rows if row[0] == "/plugin"]
        self.assertEqual(
            [
                (
                    "/plugin",
                    f"Plugin dataset entities_search {len(app.config['FACETS_ORDER']['dataset'])}",
                    7,
                    False,
                )
            ],
            plugin_rows,
        )
        self.assertFalse(
            [row for row in rows if f"&{field_name}=" in row[0]],
        )

    def test_entities_search_entity_specific_facet_template_wins(self):
        _, field_name, _ = self.expected_facets("dataset")[0]
        self.plugin_facet_templates(
            {
                f"search_facet_{field_name}.html": "<p>any entity</p>",
                f"search_facet_dataset_{field_name}.html": "<p>dataset only</p>",
            }
        )
        with self.client as client:
            response = client.get(url_for("entities_search", entity_name="dataset"))
        desktop, _, _ = self.facet_sidebar(response)
        self.assertIn("<p>dataset only</p>", desktop)
        self.assertNotIn("any entity", desktop)

    def test_entities_search_facet_hidden_by_an_empty_plugin_template(self):
        expected = self.expected_facets("dataset")
        label, field_name, _ = expected[0]
        self.plugin_facet_templates({f"search_facet_{field_name}.html": "\n  \n"})
        with self.client as client:
            response = client.get(url_for("entities_search", entity_name="dataset"))
        _, headings, rows = self.facet_sidebar(response)
        self.assertEqual([facet_label for facet_label, _, _ in expected[1:]], headings)
        self.assertFalse([row for row in rows if f"&{field_name}=" in row[0]])
        self.assertTrue(rows)

    def test_entities_search_all_facets_hidden(self):
        self.plugin_facet_templates(
            {
                f"search_facet_{field_name}.html": ""
                for field_name, _ in app.config["FACETS_ORDER"]["dataset"]
            }
        )
        with self.client as client:
            response = client.get(url_for("entities_search", entity_name="dataset"))
        desktop, headings, rows = self.facet_sidebar(response)
        self.assertEqual(([], []), (headings, rows))
        self.assertIn("No filters for this query.", desktop)

    def test_entity_details_citation_without_use_conditions_has_no_link(self):
        dataset = Dataset(title="Dataset without conditions", entity_id="no-conditions")
        dataset.version = "1"
        dataset.save()
        self.solr_orm.commit()
        with self.client as client:
            response = client.get(
                url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
            )
        self.assert200(response)
        html = response.data.decode("utf-8")
        self.assertIn("Data use conditions", get_clean_html_body(response))
        self.assertNotIn('href="#use-conditions-fields"', html)

    def test_entity_details_lists_every_dataset_contact(self):
        dataset = Dataset(title="Dataset with two contacts", entity_id="two-contacts")
        dataset.dataset_contacts = [
            {
                "name": "Alice Martin",
                "affiliation": "University of Luxembourg",
                "email": "alice.martin@example.org",
            },
            {"name": "Bob Weber", "affiliation": "LIH", "email": None},
        ]
        dataset.save()
        self.solr_orm.commit()
        with self.client as client:
            response = client.get(
                url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
            )
        self.assert200(response)
        html = response.data.decode("utf-8")
        self.assertEqual(2, html.count('class="dataset-contact"'))
        self.assertIn('href="mailto:alice.martin@example.org"', html)
        clean_text = get_clean_html_body(response)
        for expected in ("Creators", "Alice Martin", "University of Luxembourg"):
            self.assertIn(expected, clean_text)
        self.assertNotIn("Data owner", clean_text)
        self.assertIn("Bob Weber", clean_text)
        self.assertIn("LIH", clean_text)

    def test_entity_details_hides_the_creators_panel_without_contacts(self):
        dataset = Dataset(title="Dataset without contacts", entity_id="no-contacts")
        dataset.save()
        self.solr_orm.commit()
        with self.client as client:
            response = client.get(
                url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
            )
        self.assert200(response)
        html = response.data.decode("utf-8")
        self.assertEqual(0, html.count('class="dataset-contact"'))
        self.assertNotIn("Data owner", html)
        self.assertNotIn("Creators", html)

    def test_entity_details_includes_the_plugin_partials(self):
        dataset = Dataset(
            title="Dataset with plugin partials", entity_id="plugin-partials"
        )
        dataset.dataset_contacts = [{"name": "Alice Martin"}]
        dataset.file_formats = ["CSV"]
        dataset.save()
        self.solr_orm.commit()
        plugin_templates = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, plugin_templates)
        with open(path.join(plugin_templates, "dataset_extra_header.html"), "w") as f:
            f.write(
                '<div id="plugin-header">{{ dataset.file_formats | join(",") }}</div>'
            )
        with open(path.join(plugin_templates, "dataset_extra_glance.html"), "w") as f:
            f.write("<div><dt>Plugin glance</dt><dd>{{ dataset.title }}</dd></div>")
        with open(path.join(plugin_templates, "dataset_extra_panels.html"), "w") as f:
            f.write(
                '{{ macros.start_panel("Plugin panel", "plugin-panel") }}'
                "<dd>{{ facets_url.disease }}</dd>"
                "{{ macros.end_panel() }}"
            )
        original_loader = app.jinja_loader
        app.jinja_loader = jinja2.ChoiceLoader(
            [jinja2.FileSystemLoader(plugin_templates), original_loader]
        )
        self.addCleanup(app.jinja_env.cache.clear)
        self.addCleanup(setattr, app, "jinja_loader", original_loader)
        with self.client as client:
            response = client.get(
                url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
            )
        self.assert200(response)
        html = response.data.decode("utf-8")
        clean_text = get_clean_html_body(response)
        # no core glance item, the plugin row alone shows the section
        self.assertIn("At a glance", clean_text)
        self.assertIn(
            "<dt>Plugin glance</dt><dd>Dataset with plugin partials</dd>", html
        )
        self.assertIn("&amp;disease=</dd>", html)
        # the plugin header content ends the header
        self.assertIn('<div id="plugin-header">CSV</div>', html)
        self.assertLess(html.index('id="plugin-header"'), html.index("</header>"))
        # the plugin panel comes after "Technical information" and before "Creators"
        self.assertLess(
            html.index('id="technical-fields"'), html.index('id="plugin-panel-fields"')
        )
        self.assertLess(
            html.index('id="plugin-panel-fields"'), html.index('id="contacts-fields"')
        )

    def test_entity_details_hides_the_glance_section_without_items(self):
        dataset = Dataset(title="Dataset without glance", entity_id="no-glance")
        dataset.save()
        self.solr_orm.commit()
        with self.client as client:
            response = client.get(
                url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
            )
        self.assert200(response)
        self.assertNotIn("At a glance", get_clean_html_body(response))

    def test_search_finds_a_dataset_by_any_contact_name(self):
        dataset = Dataset(title="Dataset with two contacts", entity_id="two-contacts")
        dataset.dataset_contacts = [
            {"name": "Alice Martin", "affiliation": "LCSB", "email": None},
            {"name": "Bob Weber", "affiliation": "LIH", "email": None},
        ]
        dataset.save()
        self.solr_orm.commit()
        for query in ("Alice", "Bob", "Weber"):
            with self.subTest(query=query):
                with self.client as client:
                    response = client.get(
                        url_for("entities_search", entity_name="dataset", query=query)
                    )
                self.assert200(response)
                self.assertIn(
                    "Dataset with two contacts", get_clean_html_body(response)
                )

    def test_entity_by_slug(self):
        dataset = Dataset.query.get("d6ab9395-1ae3-453b-aa0e-c1de613905d8")
        with self.client as client:
            response = client.get(
                url_for(
                    "entity_by_slug", entity_name="dataset", slug_name="precisesads"
                ),
                follow_redirects=False,
            )
        self.assertEqual(301, response.status_code)
        expected_redirected_location = url_for(
            "entity_details",
            entity_name="dataset",
            entity_id=dataset.id,
            _external=True,
        )
        self.assertIn(response.location, expected_redirected_location)

    def test_entity_by_slug_projects(self):
        project = Project.query.get("dc9970e8-147a-11eb-b51f-8c8590c45a21")
        self.assertEqual(1, len(project.slugs))
        expected_redirected_location = url_for(
            "entity_details",
            entity_name="project",
            entity_id=project.id,
            _external=True,
        )
        with self.client as client:
            for slug in project.slugs:
                response = client.get(
                    url_for("entity_by_slug", entity_name="project", slug_name=slug),
                    follow_redirects=False,
                )
                self.assertEqual(301, response.status_code)
                self.assertIn(response.location, expected_redirected_location)

    def test_entity_by_slug_not_found(self):
        with self.client as client:
            response = client.get(
                url_for("entity_by_slug", entity_name="dataset", slug_name="not_found"),
                follow_redirects=False,
            )
        self.assertEqual(404, response.status_code)

    def test_entity_by_slug_invalid_entity_name(self):
        with self.client as client:
            response = client.get(
                url_for("entity_by_slug", entity_name="test", slug_name="not_found"),
                follow_redirects=False,
            )
        self.assertEqual(404, response.status_code)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_entity_details_authenticated_user(self, current_user, m):
        m.real_http = True
        m.post(
            f"{REMS_URL}/api/users/create",
            json={"success": True},
            status_code=200,
            real_http=False,
        )

        user = User("test", "test", "test")
        datasets = list(Dataset.query.all())
        first_dataset = datasets[0]
        current_user.return_value = user
        client = app.test_client()

        entity = client.get(f"/e/dataset/{first_dataset.id}")
        entity_clean_text = get_clean_html_body(entity)
        self.assertIn(first_dataset.title, entity_clean_text)
        self.assertNotIn("contact our data stewards", entity_clean_text)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_entity_details_authenticated_user_access_no_storages(
        self, current_user, m
    ):
        m.real_http = True
        m.post(
            f"{REMS_URL}/api/users/create",
            json={"success": True},
            status_code=200,
            real_http=False,
        )
        m.get(
            f"{REMS_URL}/api/applications",
            json=[],
            status_code=200,
            real_http=False,
        )

        app.config["ACCESS_HANDLERS"] = {"dataset": "RemsOidc"}
        user = User("test", "test", "test")
        datasets = list(Dataset.query.all())
        first_dataset = datasets[0]
        user.accesses = [first_dataset.id]
        first_dataset.e2e = True
        first_dataset.storages = []
        first_dataset.save(commit=True)
        current_user.return_value = user
        client = app.test_client()

        entity = client.get(f"/e/dataset/{first_dataset.id}")
        entity_clean_text = get_clean_html_body(entity)
        self.assertIn(first_dataset.title, entity_clean_text)
        self.assertIn("contact our data stewards", entity_clean_text)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_entity_details_authenticated_user_access_storages(self, current_user, m):
        m.real_http = True
        m.post(
            f"{REMS_URL}/api/users/create",
            json={"success": True},
            status_code=200,
            real_http=False,
        )
        m.get(
            f"{REMS_URL}/api/applications",
            json=[],
            status_code=200,
            real_http=False,
        )

        app.config["ACCESS_HANDLERS"] = {"dataset": "RemsOidc"}
        user = User("test", "test", "test")
        datasets = list(Dataset.query.all())
        first_dataset = datasets[0]
        user.accesses = [first_dataset.id]
        first_dataset.e2e = True
        first_dataset.storages = [
            {"location": "here", "platform": "Application/SW Platform"}
        ]
        first_dataset.save(commit=True)
        current_user.return_value = user
        client = app.test_client()
        entity = client.get(f"/e/dataset/{first_dataset.id}")
        entity_clean_text = get_clean_html_body(entity)
        self.assertIn(first_dataset.title, entity_clean_text)
        self.assertNotIn("contact our data stewards", entity_clean_text)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_entity_details_authenticated_user_access_no_known_storage(
        self, current_user, m
    ):
        m.real_http = True
        m.post(
            f"{REMS_URL}/api/users/create",
            json={"success": True},
            status_code=200,
            real_http=False,
        )
        m.get(
            f"{REMS_URL}/api/applications",
            json=[],
            status_code=200,
            real_http=False,
        )

        app.config["ACCESS_HANDLERS"] = {"dataset": "RemsOidc"}
        user = User("test", "test", "test")
        datasets = list(Dataset.query.all())
        first_dataset = datasets[0]
        user.accesses = [first_dataset.id]
        first_dataset.e2e = True
        first_dataset.storages = [{"location": "here", "platform": "link"}]
        first_dataset.save(commit=True)
        current_user.return_value = user
        client = app.test_client()
        entity = client.get(f"/e/dataset/{first_dataset.id}")
        entity_clean_text = get_clean_html_body(entity)
        self.assertIn(first_dataset.title, entity_clean_text)
        self.assertIn("contact our data stewards", entity_clean_text)

    def test_entity_details_project_deprecated_datasets(self):
        project = Project.query.get("dc9970e8-147a-11eb-b51f-8c8590c45a21")
        self.assertIsNotNone(project)

        active_dataset = Dataset("Active Test Dataset")
        active_dataset.deprecated = "Active"
        active_dataset.save()

        deprecated_dataset = Dataset("Deprecated Test Dataset")
        deprecated_dataset.deprecated = "Deprecated"
        deprecated_dataset.save()

        study = Study("Test Study")
        study.datasets = [active_dataset.id, deprecated_dataset.id]
        study.save()

        project.studies = [study.id]
        project.save()
        self.solr_orm.commit()

        with self.client as client:
            # Test default behavior (hide deprecated)
            response = client.get(f"/e/project/{project.id}")
            text = get_clean_html_body(response)
            self.assertIn("Active Test Dataset", text)
            self.assertNotIn("Deprecated Test Dataset", text)

            # Test with show_deprecated=true
            response = client.get(f"/e/project/{project.id}?show_deprecated=true")
            text = get_clean_html_body(response)
            self.assertIn("Active Test Dataset", text)
            self.assertIn("Deprecated Test Dataset", text)

    def test_study_page_shows_acronym_only_when_it_differs_from_title(self):
        distinct = Study("Long study name")
        distinct.acronym = "LSN"
        distinct.save()
        identical = Study("Same name and acronym")
        identical.acronym = "Same name and acronym"
        identical.save()
        self.solr_orm.commit()

        with self.client as client:
            distinct_text = get_clean_html_body(client.get(f"/e/study/{distinct.id}"))
            identical_text = get_clean_html_body(client.get(f"/e/study/{identical.id}"))
        self.assertIn("Acronym: LSN", distinct_text)
        self.assertNotIn("Acronym:", identical_text)

    def test_dataset_without_study_nor_samples_type_has_no_samples_type_label(self):
        dataset = Dataset(title="Dataset without study", entity_id="no-study")
        dataset.version = "1"
        dataset.save()
        self.solr_orm.commit()
        with self.client as client:
            response = client.get(
                url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
            )
        self.assert200(response)
        clean_text = get_clean_html_body(response)
        self.assertIn("General information", clean_text)
        self.assertNotIn("Type of samples collected", clean_text)

    def test_dataset_without_samples_type_shows_the_samples_type_of_its_study(self):
        dataset = Dataset(title="Dataset of a study", entity_id="study-dataset")
        dataset.save()
        study = Study("Study with samples")
        study.samples_type = ["Blood"]
        study.datasets = [dataset.id]
        study.save()
        self.solr_orm.commit()
        with self.client as client:
            response = client.get(
                url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
            )
        self.assert200(response)
        clean_text = get_clean_html_body(response)
        self.assertIn("Type of samples collected", clean_text)
        self.assertIn("Blood", clean_text)

    def test_entity_details_deprecated_dataset_not_indexed(self):
        dataset = Dataset("Deprecated Test Dataset")
        dataset.deprecated = "Deprecated"
        dataset.save(commit=True)
        response = self.client.get(f"/e/dataset/{dataset.id}")
        self.assertIn('<meta name="robots" content="noindex">', response.text)
        dataset.deprecated = "Active"
        dataset.save(commit=True)
        response = self.client.get(f"/e/dataset/{dataset.id}")
        self.assertNotIn('name="robots"', response.text)

    def _get_json_ld(self, url, json_ld_type):
        """Parses every JSON-LD script of a page and returns the one of the given @type."""
        with self.client as client:
            response = client.get(url)
        self.assertEqual(response.status_code, 200)
        scripts = re.findall(
            r'<script type="application/ld\+json">(.*?)</script>',
            response.data.decode("utf-8"),
            re.S,
        )
        json_lds = [json.loads(script) for script in scripts]
        return next(item for item in json_lds if item.get("@type") == json_ld_type)

    def test_dataset_json_ld(self):
        # issue #104: the JSON-LD was built by hand in Jinja, the title was HTML-escaped
        # and put in "description", and keywords were a JSON array wrapped in quotes.
        dataset = Dataset('Mice & "men" <study>')
        dataset.description = 'A "real" description & more'
        dataset.version = "1.2"
        dataset.data_types = ["RNA-seq"]
        dataset.dataset_contacts = [
            {"name": "Jane Doe", "affiliation": "LCSB", "email": "jane@example.org"},
            {"name": "John Roe", "affiliation": None, "email": None},
        ]
        dataset.save()
        self.solr_orm.commit()
        url = url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
        json_ld = self._get_json_ld(url, "Dataset")
        self.assertEqual('Mice & "men" <study>', json_ld["name"])
        self.assertEqual('A "real" description & more', json_ld["description"])
        self.assertEqual(dataset.id, json_ld["identifier"])
        self.assertTrue(json_ld["url"].endswith(url))
        self.assertEqual("1.2", json_ld["version"])
        self.assertEqual(["RNA-seq"], json_ld["measurementTechnique"])
        self.assertIn("RNA-seq", json_ld["keywords"])
        self.assertIn("license", json_ld)
        self.assertEqual("DataCatalog", json_ld["includedInDataCatalog"]["@type"])
        self.assertEqual(
            [
                {
                    "@type": "Person",
                    "name": "Jane Doe",
                    "affiliation": {"@type": "Organization", "name": "LCSB"},
                    "email": "jane@example.org",
                },
                {"@type": "Person", "name": "John Roe"},
            ],
            json_ld["creator"],
        )

    def test_dataset_json_ld_without_description(self):
        dataset = Dataset("Dataset without description")
        dataset.save()
        self.solr_orm.commit()
        url = url_for("entity_details", entity_name="dataset", entity_id=dataset.id)
        json_ld = self._get_json_ld(url, "Dataset")
        self.assertEqual("Dataset without description", json_ld["name"])
        self.assertNotEqual(json_ld["name"], json_ld["description"])
        self.assertIn("Dataset without description", json_ld["description"])
        self.assertNotIn("version", json_ld)

    def test_study_json_ld(self):
        study = Study('Study "quoted" & co')
        study.acronym = "SQC"
        study.description = "Study description"
        study.save()
        self.solr_orm.commit()
        url = url_for("entity_details", entity_name="study", entity_id=study.id)
        json_ld = self._get_json_ld(url, "Study")
        self.assertEqual('Study "quoted" & co', json_ld["name"])
        self.assertEqual("SQC", json_ld["alternateName"])
        self.assertEqual("Study description", json_ld["description"])
        self.assertEqual(study.id, json_ld["identifier"])

    def test_json_ld_identifier_lists_former_ids(self):
        study = Study("Study with a former id")
        study.former_ids = ["former-study-id-104"]
        study.save()
        self.solr_orm.commit()
        url = url_for("entity_details", entity_name="study", entity_id=study.id)
        json_ld = self._get_json_ld(url, "Study")
        self.assertEqual([study.id, "former-study-id-104"], json_ld["identifier"])

    def test_project_json_ld(self):
        project = Project('Project "quoted" & co')
        project.project_name = "PQC"
        project.funded_by = "IMI1 - Call 8 (Grant number 115582)"
        project.keywords = ["asthma", "COPD"]
        project.save()
        self.solr_orm.commit()
        url = url_for("entity_details", entity_name="project", entity_id=project.id)
        json_ld = self._get_json_ld(url, "Project")
        self.assertEqual('Project "quoted" & co', json_ld["name"])
        self.assertEqual("PQC", json_ld["alternateName"])
        self.assertEqual(["asthma", "COPD"], json_ld["keywords"])
        self.assertEqual(
            {
                "@type": "Grant",
                "identifier": "115582",
                "funder": {"@type": "Organization", "name": "IMI1 - Call 8"},
            },
            json_ld["funding"],
        )
        self.assertNotIn("sameAs", json_ld)

    def test_project_json_ld_funding_shapes(self):
        cases = {
            "IMI1 - Call 8 (Grant number 115582)": {
                "@type": "Grant",
                "identifier": "115582",
                "funder": {"@type": "Organization", "name": "IMI1 - Call 8"},
            },
            "FNR (Grant number NCER-PD)": {
                "@type": "Grant",
                "identifier": "NCER-PD",
                "funder": {"@type": "Organization", "name": "FNR"},
            },
            "Horizon 2020 (Grant 1234)": {
                "@type": "Grant",
                "identifier": "1234",
                "funder": {"@type": "Organization", "name": "Horizon 2020"},
            },
            # an empty grant number must not turn the word "number" into the identifier
            "IMI2 (Grant number )": {
                "@type": "Grant",
                "funder": {"@type": "Organization", "name": "IMI2"},
            },
            "Some funder": {"@type": "Grant", "name": "Some funder"},
        }
        for funded_by, expected in cases.items():
            with self.subTest(funded_by=funded_by):
                project = Project("Funded project")
                project.funded_by = funded_by
                self.assertEqual(expected, project.get_json_ld_funding())

    def test_get_entity(self):
        datasets = list(Dataset.query.all())
        if len(datasets) > 0:
            entity = get_entity("dataset", datasets[0].id)
            self.assertEqual(datasets[0].title, entity.title)

    def test_about(self):
        with self.client as client:
            about_page = client.get("/about")
            self.assertIn("Data Catalogue - About", about_page.data.decode("utf-8"))

    def test_help(self):
        with self.client as client:
            help_page = client.get("/help")
            self.assertIn("Data Catalogue - Help", help_page.data.decode("utf-8"))

    def test_export_dats_entity(self):
        projects = list(Project.query.all())
        self.assertTrue(projects)
        with self.client as client:
            export_response = client.get(
                f"/e/project/{projects[0].id}/export_dats_entity",
                follow_redirects=True,
            )
            self.assert200(export_response)
            data = export_response.data.decode("utf-8")
            self.assertIn(projects[0].id, data)

    def test_request_access_require_login(self):
        app.config["ACCESS_HANDLERS"] = {"dataset": "Rems"}
        datasets = list(Dataset.query.all())
        if len(datasets) > 0:
            with self.client as client:
                dataset = datasets[0]
                dataset.e2e = True
                dataset.save(commit=True)
                request_access_response = client.get(
                    url_for(
                        "request_access", entity_name="dataset", entity_id=dataset.id
                    )
                )
                self.assertIn(url_for("login"), request_access_response.location)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_request_access_get(self, current_user, m):
        m.real_http = True
        m.post(
            f"{REMS_URL}/api/users/create",
            json={"success": True},
            status_code=200,
            real_http=False,
        )
        m.get(
            f"{REMS_URL}/api/catalogue-items",
            json=[],
            status_code=200,
            real_http=False,
        )
        app.config["ACCESS_HANDLERS"] = {"dataset": "Rems"}

        user = User("test", "test", "test")
        current_user.return_value = user
        client = app.test_client()

        datasets = list(Dataset.query.all())
        if len(datasets) > 0:
            request_access_response = client.get(
                url_for(
                    "request_access", entity_name="dataset", entity_id=datasets[0].id
                )
            )
            cleanregex = re.compile("<.*?>|&([a-z0-9]+|#[0-9]{1,6}|#x[0-9a-f]{1,6});")
            request_access_response = re.sub(
                cleanregex, " ", request_access_response.data.decode("utf-8")
            )
            request_access_response = re.sub(r"\s+", " ", request_access_response)
            self.assertIn(
                f"Request access to {datasets[0].title}", request_access_response
            )

    def test_request_access_no_access_handler(self):
        datasets = list(Dataset.query.all())
        if len(datasets) > 0:
            app.config["ACCESS_HANDLERS"] = {"dataset": None}

            with self.client as client:
                datacatalog.get_access_handler = MagicMock()
                datacatalog.get_access_handler.return_value = {}
                request_access_response = client.get(
                    url_for(
                        "request_access",
                        entity_name="dataset",
                        entity_id=datasets[0].id,
                    )
                )
                self.assertIn(
                    "Error 400 - No compatible request handlers for this entity",
                    request_access_response.data.decode("utf-8"),
                )

    def _mock_rems_requests(
        self, m, field_type="text", license_id=2, use_conditions=None
    ):
        """Common setup for REMS request access tests"""
        m.real_http = True
        m.post(f"{REMS_URL}/api/users/create", json={"success": True})

        datasets = list(Dataset.query.all())
        dataset = datasets[0] if datasets else None
        self.assertIsNotNone(dataset, "No datasets available for testing")
        dataset.e2e = True
        dataset.form_id = 1
        if use_conditions is not None:
            dataset.use_conditions = use_conditions
        dataset.save(commit=True)

        if field_type == "attachment":
            form_field = {
                "field/id": "attachment_field",
                "field/title": {"en": "Upload Document"},
                "field/type": "attachment",
                "field/optional": False,
            }
        else:
            form_field = {
                "field/id": "fld1",
                "field/title": {"en": "Test Field"},
                "field/type": "text",
                "field/optional": False,
            }

        catalogue_item_data = {
            "id": 1,
            "resid": dataset.id,
            "formid": 1,
            "wfid": REMS_WORKFLOW_ID,
            "resource-id": 1,
            "archived": False,
            "localizations": {"en": {"title": "Test Dataset"}},
            "start": "2023-01-01T00:00:00Z",
            "organization": {"organization/id": REMS_ORGANIZATION_ID},
            "expired": False,
            "end": None,
            "enabled": True,
        }
        m.get(f"{REMS_URL}/api/catalogue-items", json=[catalogue_item_data])
        m.get(
            f"{REMS_URL}/api/forms/1",
            json={
                "form/id": 1,
                "archived": False,
                "enabled": True,
                "organization": {
                    "organization/id": REMS_ORGANIZATION_ID,
                    "organization/short-name": {"en": "Test Org"},
                    "organization/name": {"en": "Test Organization"},
                },
                "form/fields": [form_field],
            },
        )
        m.get(
            f"{REMS_URL}/api/resources/1",
            json={
                "id": 1,
                "resid": dataset.id,
                "enabled": True,
                "archived": False,
                "organization": {
                    "organization/id": REMS_ORGANIZATION_ID,
                    "organization/short-name": {"en": "Test Org"},
                    "organization/name": {"en": "Test Organization"},
                },
                "licenses": [
                    {
                        "id": license_id,
                        "licensetype": "license",
                        "organization": {
                            "organization/id": REMS_ORGANIZATION_ID,
                            "organization/short-name": {"en": "Test Org"},
                            "organization/name": {"en": "Test Organization"},
                        },
                        "enabled": True,
                        "archived": False,
                        "localizations": {
                            "en": {
                                "title": "Test License",
                                "textcontent": "http://example.com/license",
                            }
                        },
                    }
                ],
                "resource/duo": {},
            },
        )
        m.post(
            f"{REMS_URL}/api/applications/create",
            json={"success": True, "application-id": 123},
        )
        m.post(f"{REMS_URL}/api/applications/save-draft", json={"success": True})
        m.post(f"{REMS_URL}/api/applications/accept-licenses", json={"success": True})
        if field_type == "attachment":
            m.post(
                f"{REMS_URL}/api/applications/add-attachment",
                json={"success": True, "id": 456},
            )
        m.post(f"{REMS_URL}/api/applications/submit", json={"success": True})

        app.config["ACCESS_HANDLERS"] = {"dataset": "Rems"}
        app.config["WTF_CSRF_ENABLED"] = False

        return dataset

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_request_access_invalid_form(self, current_user, m):
        """Test invalid form submission returns form with validation errors"""
        dataset = self._mock_rems_requests(m, field_type="text", license_id=1)
        current_user.return_value = User("test", "test", "test")
        client = app.test_client()

        request_access_response = client.post(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id)
        )
        cleanregex = re.compile("<.*?>|&([a-z0-9]+|#[0-9]{1,6}|#x[0-9a-f]{1,6});")
        response_text = re.sub(
            cleanregex, " ", request_access_response.data.decode("utf-8")
        )
        response_text = re.sub(r"\s+", " ", response_text)
        self.assertIn(f"Request access to {dataset.title}", response_text)

    TWO_USE_CONDITIONS = [
        {
            "use_condition_note": "Use for research only",
            "use_class": "RS",
            "use_class_label": "Research",
            "use_condition_rule": "PERMISSION",
            "use_class_note": "",
        },
        {
            "use_condition_note": "Publish the results",
            "use_class": "PUB",
            "use_class_label": "Publication required",
            "use_condition_rule": "OBLIGATION",
            "use_class_note": "",
        },
    ]

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_request_access_accept_all_use_conditions_helper(self, current_user, m):
        """one checkbox ticks all the use conditions (UI helper only)"""
        dataset = self._mock_rems_requests(
            m, license_id=2, use_conditions=self.TWO_USE_CONDITIONS
        )
        current_user.return_value = User("test", "test", "test")
        client = app.test_client()
        response = client.get(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id)
        )
        self.assertEqual(200, response.status_code)
        page = response.data.decode("utf-8")
        self.assertIn('id="accept-all-use-conditions"', page)
        self.assertIn('aria-controls="use_condition_0 use_condition_1"', page)
        self.assertIn('<label for="accept-all-use-conditions"', page)
        self.assertIn('id="use_condition_0"', page)
        self.assertIn('id="use_condition_1"', page)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_request_access_accept_all_helper_hidden_without_conditions(
        self, current_user, m
    ):
        """the helper is only rendered when there are 2+ use conditions"""
        dataset = self._mock_rems_requests(m, license_id=2, use_conditions=[])
        current_user.return_value = User("test", "test", "test")
        client = app.test_client()
        response = client.get(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id)
        )
        self.assertEqual(200, response.status_code)
        self.assertNotIn('id="accept-all-use-conditions"', response.data.decode())

        dataset = self._mock_rems_requests(
            m, license_id=2, use_conditions=self.TWO_USE_CONDITIONS[:1]
        )
        response = client.get(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id)
        )
        self.assertEqual(200, response.status_code)
        page = response.data.decode()
        self.assertIn('id="use_condition_0"', page)
        self.assertNotIn('id="accept-all-use-conditions"', page)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_request_access_use_conditions_still_validated(self, current_user, m):
        """the helper is not a form field, each condition is still required"""
        dataset = self._mock_rems_requests(
            m, license_id=2, use_conditions=self.TWO_USE_CONDITIONS
        )
        current_user.return_value = User("test", "test", "test")
        client = app.test_client()
        response = client.post(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id),
            data={
                "fld1": "test",
                "license_2": "on",
                "use_condition_0": "on",
                "submit": "Send",
            },
        )
        self.assertEqual(200, response.status_code)
        self.assertIn("You must accept this condition", response.data.decode())
        self.assertFalse(
            any(
                request.path == "/api/applications/submit"
                for request in m.request_history
            )
        )

        response = client.post(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id),
            data={
                "fld1": "test",
                "license_2": "on",
                "use_condition_0": "on",
                "use_condition_1": "on",
                "submit": "Send",
            },
        )
        self.assertEqual(302, response.status_code)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_request_access_success(self, current_user, m):
        """Test successful request access with text field"""
        dataset = self._mock_rems_requests(m, field_type="text", license_id=2)
        current_user.return_value = User("test", "test", "test")
        client = app.test_client()
        response = client.post(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id),
            data={"fld1": "test", "license_2": "on", "submit": "Send"},
        )

        self.assertIn(response.status_code, [200, 302])
        if response.status_code == 200:
            response_text = response.data.decode("utf-8")
            self.assertNotIn("error", response_text.lower())
        elif response.status_code == 302:
            expected_location = url_for(
                "entity_details", entity_name="dataset", entity_id=dataset.id
            )
            self.assertEqual(response.location, expected_location)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_request_access_attachment_field_validators(self, current_user, m):
        """Test attachment field validators work during form validation"""
        dataset = self._mock_rems_requests(
            m, field_type="attachment", license_id=REMS_LICENSES[0]
        )
        current_user.return_value = User("test", "test", "test")
        client = app.test_client()

        form_response = client.get(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id)
        )
        self.assertEqual(200, form_response.status_code)
        self.assertIn("attachment_field", form_response.data.decode("utf-8"))

        invalid_response = client.post(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id),
            data={
                "attachment_field": (BytesIO(b"test"), "test.txt", "text/plain"),
                f"license_{REMS_LICENSES[0]}": "on",
                "submit": "Send",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(200, invalid_response.status_code)
        self.assertNotIn(
            "Access request sent successfully", invalid_response.data.decode("utf-8")
        )

        valid_response = client.post(
            url_for("request_access", entity_name="dataset", entity_id=dataset.id),
            data={
                "attachment_field": (BytesIO(b"test"), "test.pdf", "application/pdf"),
                f"license_{REMS_LICENSES[0]}": "on",
                "submit": "Send",
            },
            content_type="multipart/form-data",
        )
        self.assertNotIn(
            "File extension not in jpg, png, pdf", valid_response.data.decode("utf-8")
        )

    def test_custom_static(self):
        # Create a temporary directory
        self.test_dir = tempfile.mkdtemp()
        app.config["CUSTOM_STATIC_PATH"] = self.test_dir

        filepath = path.join(self.test_dir, "test.pdf")
        with open(filepath, "w") as f:
            f.write("test_line")

        with self.client as client:
            url = "/static_plugin" + filepath + "/"
            response = client.get(url)
        self.assertEqual(response.status_code, 404)
        # Remove the directory after the test
        shutil.rmtree(self.test_dir)

    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_my_applications(self, current_user, m):
        m.real_http = True
        m.post(
            f"{REMS_URL}/api/users/create",
            json={"success": True},
            status_code=200,
            real_http=False,
        )
        m.get(
            f"{REMS_URL}/api/my-applications",
            json=[
                {
                    "application/id": 123,
                    "application/state": "application.state/submitted",
                    "application/accepted-licenses": {"test-user": [1]},
                    "application/first-submitted": "2023-01-01T12:00:00Z",
                    "application/applicant": {
                        "userid": "test-user",
                        "name": "Test User",
                        "email": "test@example.com",
                    },
                    "application/resources": [
                        {
                            "catalogue-item/id": 1,
                            "resource/ext-id": "test-dataset-id",
                            "catalogue-item/title": {"en": "Test Dataset"},
                            "catalogue-item/infourl": {"en": "http://example.com"},
                            "catalogue-item/start": "2023-01-01T00:00:00Z",
                            "catalogue-item/end": None,
                            "catalogue-item/expired": False,
                            "catalogue-item/enabled": True,
                            "catalogue-item/archived": False,
                            "resource/id": 1,
                        }
                    ],
                    "application/forms": [],
                    "application/workflow": {"workflow/id": 3},
                    "application/created": "2023-01-01T00:00:00Z",
                    "application/modified": "2023-01-01T12:00:00Z",
                    "application/last-activity": "2023-01-01T12:00:00Z",
                },
                {
                    "application/id": 124,
                    "application/state": "application.state/approved",
                    "application/accepted-licenses": {"test-user": [1, 2]},
                    "application/first-submitted": "2023-01-02T10:00:00Z",
                    "application/applicant": {
                        "userid": "test-user",
                        "name": "Test User",
                        "email": "test@example.com",
                    },
                    "application/resources": [
                        {
                            "catalogue-item/id": 2,
                            "resource/ext-id": "another-dataset",
                            "catalogue-item/title": {"en": "Another Dataset"},
                            "catalogue-item/infourl": {"en": "http://example.com"},
                            "catalogue-item/start": "2023-01-02T00:00:00Z",
                            "catalogue-item/end": None,
                            "catalogue-item/expired": False,
                            "catalogue-item/enabled": True,
                            "catalogue-item/archived": False,
                            "resource/id": 2,
                        }
                    ],
                    "application/forms": [],
                    "application/workflow": {"workflow/id": 3},
                    "application/created": "2023-01-02T00:00:00Z",
                    "application/modified": "2023-01-02T15:00:00Z",
                    "application/last-activity": "2023-01-02T15:00:00Z",
                },
            ],
            status_code=200,
            real_http=False,
        )

        app.config["ACCESS_HANDLERS"] = {"dataset": "Rems"}
        user = User("test", "test", "test")
        current_user.return_value = user
        client = app.test_client()
        applications = client.get(url_for("my_applications", entity_name="dataset"))
        cleanrgex = re.compile("<.*?>")
        applications_cleantext = re.sub(
            cleanrgex, " ", applications.data.decode("utf-8")
        )
        applications_cleantext = re.sub(r"\s+", " ", applications_cleantext)
        self.assertIn("My data access requests", applications_cleantext)

    @patch("datacatalog.acces_handler.rems_handler.RemsAccessHandler.my_applications")
    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_my_applications_none_state(self, current_user, my_applications, m):
        """
        Tests that unknown application states are handled gracefully by the `my-applications` web controller
        """
        m.real_http = True
        m.post(
            f"{REMS_URL}/api/users/create",
            json={"success": True},
            status_code=200,
            real_http=False,
        )

        app.config["ACCESS_HANDLERS"] = {"dataset": "Rems"}
        # Mocking the current user
        user = User("test", "test", "test")
        current_user.return_value = user

        # Mocking the list of applications
        app_id = "2023/1"
        mock_application = Application(
            application_id=app_id,
            state=None,
            entity_id=1,
            entity_title="Test dataset",
            creation_date="2023/09/01",
            applicant_id=user.id,
        )
        my_applications.return_value = [mock_application]

        client = app.test_client()
        with self.assertLogs(
            "datacatalog.controllers.web_controllers", level="ERROR"
        ) as logs:
            res = client.get(url_for("my_applications", entity_name="dataset"))
            self.assert200(res, "Page should load correctly")

            res_text = res.data.decode("utf-8")
            self.assertNotIn(app_id, res_text)
            self.assertIn("An error occurred while loading some applications", res_text)

        assert len(logs.output) == 1
        assert (
            "An error occurred while loading some applications: Unknown state retrieved"
            in logs.output[0]
        )

    @staticmethod
    def _unsigned_jwt(claims):
        def encode(part):
            return (
                base64.urlsafe_b64encode(json.dumps(part).encode()).decode().rstrip("=")
            )

        return f"{encode({'alg': 'none'})}.{encode(claims)}.signature"

    def _get_page_logged_in(self, endpoint, config, user):
        base_config = {"SHOW_LOGIN": True, "ACCESS_HANDLERS": {"dataset": "Email"}}
        with (
            patch.dict(app.config, {**base_config, **config}),
            patch("flask_login.utils._get_user") as current_user,
        ):
            current_user.return_value = user
            return app.test_client().get(url_for(endpoint))

    def _oidc_user(self, claims=None, accesses=None):
        id_token = self._unsigned_jwt(claims or {"name": "Test"})
        return User(
            "test",
            "test@example.com",
            "Test",
            True,
            accesses,
            extra={"id_token": id_token, "access_token": "secret-access-token"},
        )

    def test_my_account_lists_identity_claims(self):
        claims = {
            "name": "Jane Doe",
            "email": "jane@example.com",
            "preferred_username": "jane.doe|ul",
            "acr": "bronze",
            "realm_access": {"roles": ["ACCESS::dataset-1", "offline_access"]},
            "groups": ["staff", "researchers"],
            "nonce": "technical-nonce-value",
            "exp": 1234567890,
            "custom_claim": "custom-value",
        }
        user = self._oidc_user(claims, accesses=["dataset-1"])
        response = self._get_page_logged_in(
            "my_account",
            {"AUTHENTICATION_METHOD": "PYOIDC"},
            user,
        )
        self.assert200(response)
        page = response.data.decode("utf-8")
        self.assertIn("<h1", page)
        self.assertIn("My account", page)
        self.assertIn("Jane Doe", page)
        self.assertIn("jane@example.com", page)
        self.assertIn("jane.doe|ul", page)
        self.assertIn("Username", page)
        self.assertNotIn("bronze", page)
        self.assertNotIn("realm_access", page)
        self.assertNotIn("offline_access", page)
        self.assertIn("staff, researchers", page)
        self.assertIn("custom_claim", page)
        self.assertIn("custom-value", page)
        self.assertIn("dataset-1", page)
        self.assertNotIn("technical-nonce-value", page)
        self.assertNotIn("1234567890", page)
        self.assertNotIn(user.extra["id_token"], page)
        self.assertNotIn("secret-access-token", page)

    def test_my_account_not_found_without_pyoidc(self):
        response = self._get_page_logged_in(
            "my_account", {"AUTHENTICATION_METHOD": "LDAP"}, self._oidc_user()
        )
        self.assertEqual(response.status_code, 404)

    def test_my_account_requires_login(self):
        with patch.dict(app.config, {"AUTHENTICATION_METHOD": "PYOIDC"}):
            response = app.test_client().get(url_for("my_account"))
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("account", response.location.split("?")[0])

    def test_user_menu_account_link_with_pyoidc(self):
        response = self._get_page_logged_in(
            "about", {"AUTHENTICATION_METHOD": "PYOIDC"}, self._oidc_user()
        )
        page = response.data.decode("utf-8")
        self.assertIn('id="account_link"', page)
        self.assertIn(f'href="{url_for("my_account")}"', page)
        self.assertNotIn("Account (opens in a new tab)", page)

    def test_user_menu_no_account_link_with_ldap(self):
        response = self._get_page_logged_in(
            "about", {"AUTHENTICATION_METHOD": "LDAP"}, self._oidc_user()
        )
        page = response.data.decode("utf-8")
        self.assertIn('id="logout_btn"', page)
        self.assertNotIn('id="account_link"', page)

    def test_user_menu_no_account_link_when_anonymous(self):
        with patch.dict(
            app.config, {"SHOW_LOGIN": True, "AUTHENTICATION_METHOD": "PYOIDC"}
        ):
            page = app.test_client().get(url_for("about")).data.decode("utf-8")
        self.assertNotIn('id="account_link"', page)

    @patch("datacatalog.acces_handler.rems_handler.RemsAccessHandler.my_applications")
    @patch("flask_login.utils._get_user")
    @requests_mock.Mocker()
    def test_my_applications_rems_links(self, current_user, my_applications, m):
        """
        Each request listed in "My data access requests" links to its page in REMS
        """
        m.real_http = True
        m.post(
            f"{REMS_URL}/api/users/create",
            json={"success": True},
            status_code=200,
            real_http=False,
        )
        app.config["ACCESS_HANDLERS"] = {"dataset": "Rems"}
        user = User("test", "test", "test")
        current_user.return_value = user
        my_applications.return_value = [
            Application(
                application_id=123,
                state=ApplicationState.submitted,
                entity_id=1,
                entity_title="Test dataset",
                creation_date=datetime(2023, 9, 1),
                applicant_id=user.id,
                external_id="2023/1",
            )
        ]

        client = app.test_client()
        res = client.get(url_for("my_applications", entity_name="dataset"))
        self.assert200(res)
        res_text = res.data.decode("utf-8")
        expected_url = f"{REMS_URL.rstrip('/')}/application/123"
        self.assertIn(f'href="{expected_url}"', res_text)
        self.assertIn('target="_blank" rel="noopener"', res_text)
        self.assertIn('title="Open in REMS"', res_text)
        self.assertNotIn("align-top", res_text)
        self.assertIn('class="hidden py-3 pr-4 align-middle', res_text)
        self.assertIn(
            'aria-label="Open request 2023/1 for Test dataset in REMS (opens in a new tab)"',
            res_text,
        )

    @patch("datacatalog.controllers.web_controllers.get_access_handler")
    @patch("flask_login.utils._get_user")
    def test_my_applications_no_rems_links_without_rems(
        self, current_user, get_access_handler
    ):
        """
        Without a REMS access handler, requests don't link to REMS
        """

        class NonRemsHandler:
            ALLOW_USER_ACTIONS = False
            HIDE_APPROVED = False

            def my_applications(self):
                return [
                    Application(
                        application_id=123,
                        state=ApplicationState.submitted,
                        entity_id=1,
                        entity_title="Test dataset",
                        creation_date=datetime(2023, 9, 1),
                        applicant_id="test",
                    )
                ]

        get_access_handler.return_value = NonRemsHandler()
        current_user.return_value = User("test", "test", "test")
        # the navbar builds its own handler from this setting, keep it away from REMS
        app.config["ACCESS_HANDLERS"] = {"dataset": "Email"}

        client = app.test_client()
        res = client.get(url_for("my_applications", entity_name="dataset"))
        self.assert200(res)
        res_text = res.data.decode("utf-8")
        self.assertIn("Test dataset", res_text)
        self.assertNotIn("data-rems-link", res_text)
        self.assertNotIn("/application/123", res_text)

    def tearDown(self):
        app.config["_solr_orm"].delete(query="*:*")
        app.config["_solr_orm"].commit()
