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

from datetime import datetime
from unittest.mock import patch

from rdflib import Graph, Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import DCAT, DCTERMS, FOAF, RDF, RDFS, SH, SKOS, XSD

from datacatalog import app
from datacatalog.exporter.dcat_ap_lu_exporter import (
    DCATAPExporter,
    DCATAPLUExporter,
    SPDX,
    VCARD,
    UnsupportedEntityException,
    parse_byte_size,
    unique_ignoring_case,
)
from datacatalog.models.dataset import Dataset
from datacatalog.models.project import Project
from datacatalog.models.study import Study
from tests.base_test import BaseTest
from tests.exporter.dcat_ap_lu_validation import (
    IRI_PROPERTY_SHAPES,
    THEME_TAXONOMY_SHAPE,
    assert_conforms_to_dcat_ap_lu,
    load_original_shapes,
)

MINIMAL_SETTINGS = {
    "EXPORT_DCAT_AP_LU_PUBLISHER_URI": "https://publisher.example.org/",
    "EXPORT_DCAT_AP_LU_PUBLISHER_NAME": "Example publisher",
    "EXPORT_DCAT_AP_LU_CONTACT_POINT_EMAIL": "catalogue@example.org",
}
FULL_SETTINGS = dict(
    MINIMAL_SETTINGS,
    EXPORT_DCAT_AP_LU_CONTACT_POINT_NAME="Catalogue team",
    EXPORT_DCAT_AP_LU_LANGUAGE="ENG",
    EXPORT_DCAT_AP_LU_THEMES=["HEAL"],
    EXPORT_DCAT_AP_LU_LICENSE="http://publications.europa.eu/resource/authority/licence/CC_BY_4_0",
)
UNSET_SETTINGS = {
    "EXPORT_DCAT_AP_LU_CONTACT_POINT_NAME": None,
    "EXPORT_DCAT_AP_LU_LANGUAGE": None,
    "EXPORT_DCAT_AP_LU_THEMES": None,
    "EXPORT_DCAT_AP_LU_LICENSE": None,
}
EU = "http://publications.europa.eu/resource/authority/"


class TestDCATAPLUExporter(BaseTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.solr_orm = app.config["_solr_orm"]
        cls.solr_orm.delete_fields()
        cls.solr_orm.create_fields()

    def setUp(self):
        self.solr_orm.delete(query="*:*")
        self.open_dataset = Dataset(title="Open dataset", entity_id="open-dataset")
        self.open_dataset.description = "Gene expression of a cohort"
        self.open_dataset.dataset_link_href = "https://data.example.org/open"
        self.open_dataset.disease = ["Parkinson's disease", "parkinson's disease"]
        self.open_dataset.data_types = ["RNA-seq", "Genomics"]
        self.open_dataset.dataset_created = datetime(2021, 3, 4)
        self.open_dataset.dataset_modified = datetime(2022, 5, 6)
        self.open_dataset.size = "1.5 GB"
        self.open_dataset.checksum = "D41D8CD98F00B204E9800998ECF8427E"
        self.open_dataset.checksum_algorithm = "MD5"
        self.open_dataset.set_computed_values()
        self.open_dataset.save()
        self.controlled_dataset = Dataset(
            title="Controlled dataset", entity_id="controlled-dataset"
        )
        self.controlled_dataset.set_computed_values()
        self.controlled_dataset.save()
        study = Study(title="Study", entity_id="study-1")
        study.datasets = [self.open_dataset.id]
        study.save()
        project = Project(title="Project", entity_id="project-1")
        project.keywords = ["Genomics", "Neurodegeneration"]
        project.datasets = [self.open_dataset.id]
        project.save()
        other_project = Project(title="Other project", entity_id="project-2")
        other_project.keywords = ["Cohort"]
        other_project.studies = [study.id]
        other_project.save()
        self.solr_orm.commit()
        self.open_dataset = Dataset.query.get(self.open_dataset.id)
        self.controlled_dataset = Dataset.query.get(self.controlled_dataset.id)

    def build(self, settings, dataset=None):
        with patch.dict(app.config, dict(UNSET_SETTINGS, **settings)):
            with app.test_request_context():
                exporter = DCATAPLUExporter()
                return exporter.build_graph(dataset or self.open_dataset)

    def dataset_node(self, graph):
        return next(graph.subjects(RDF.type, DCAT.Dataset))

    def test_mapped_properties(self):
        graph = self.build(FULL_SETTINGS)
        node = self.dataset_node(graph)
        self.assertTrue(str(node).endswith("/e/dataset/open-dataset#dataset"))
        page = URIRef(str(node).removesuffix("#dataset"))
        self.assertEqual(
            Literal("Open dataset", lang="en"), graph.value(node, DCTERMS.title)
        )
        self.assertEqual(
            Literal("Gene expression of a cohort", lang="en"),
            graph.value(node, DCTERMS.description),
        )
        self.assertEqual(Literal("open-dataset"), graph.value(node, DCTERMS.identifier))
        self.assertEqual(page, graph.value(node, DCAT.landingPage))
        self.assertEqual(
            Literal("2021-03-04", datatype=XSD.date), graph.value(node, DCTERMS.issued)
        )
        self.assertEqual(
            Literal("2022-05-06", datatype=XSD.date),
            graph.value(node, DCTERMS.modified),
        )
        self.assertEqual(
            URIRef(EU + "access-right/PUBLIC"), graph.value(node, DCTERMS.accessRights)
        )
        self.assertEqual(
            [URIRef(EU + "data-theme/HEAL")], list(graph.objects(node, DCAT.theme))
        )
        self.assertEqual(
            URIRef(EU + "language/ENG"), graph.value(node, DCTERMS.language)
        )
        self.assertIsNone(graph.value(node, URIRef("https://w3id.org/dpv#hasData")))

        publisher = graph.value(node, DCTERMS.publisher)
        self.assertEqual(URIRef("https://publisher.example.org/"), publisher)
        self.assertIn((publisher, RDF.type, FOAF.Organization), graph)
        self.assertEqual(
            Literal("Example publisher", lang="en"), graph.value(publisher, FOAF.name)
        )

        contact = graph.value(node, DCAT.contactPoint)
        self.assertEqual(
            URIRef("mailto:catalogue@example.org"), graph.value(contact, VCARD.hasEmail)
        )
        self.assertEqual(
            Literal("Catalogue team", lang="en"), graph.value(contact, VCARD.fn)
        )

        distribution = graph.value(node, DCAT.distribution)
        self.assertEqual(
            Literal("Open dataset", lang="en"), graph.value(distribution, DCTERMS.title)
        )
        self.assertEqual(page, graph.value(distribution, DCAT.accessURL))
        self.assertEqual(
            URIRef(EU + "language/ENG"), graph.value(distribution, DCTERMS.language)
        )
        rights = graph.value(distribution, DCTERMS.rights)
        self.assertEqual(
            Literal("Open access", lang="en"), graph.value(rights, RDFS.label)
        )
        self.assertEqual(
            URIRef(FULL_SETTINGS["EXPORT_DCAT_AP_LU_LICENSE"]),
            graph.value(distribution, DCTERMS.license),
        )
        self.assertEqual(
            Literal(1500000000, datatype=XSD.nonNegativeInteger),
            graph.value(distribution, DCAT.byteSize),
        )
        checksum = graph.value(distribution, SPDX.checksum)
        self.assertEqual(
            SPDX.checksumAlgorithm_md5, graph.value(checksum, SPDX.algorithm)
        )
        self.assertEqual(
            "d41d8cd98f00b204e9800998ecf8427e",
            str(graph.value(checksum, SPDX.checksumValue)),
        )

    def test_keywords_from_projects_diseases_and_data_types(self):
        graph = self.build(MINIMAL_SETTINGS)
        keywords = sorted(
            str(k) for k in graph.objects(self.dataset_node(graph), DCAT.keyword)
        )
        self.assertEqual(
            sorted(
                [
                    "Genomics",
                    "Neurodegeneration",
                    "Cohort",
                    "Parkinson's disease",
                    "RNA-seq",
                ]
            ),
            keywords,
        )

    def test_add_dataset_uses_the_projects_given(self):
        given = Project(title="Given project", entity_id="given")
        given.keywords = ["Given keyword"]
        graph = Graph()
        with patch.dict(app.config, dict(UNSET_SETTINGS, **MINIMAL_SETTINGS)):
            with (
                app.test_request_context(),
                patch(
                    "datacatalog.exporter.dcat_ap_lu_exporter.linked_projects"
                ) as linked_projects,
            ):
                node = DCATAPLUExporter().add_dataset(graph, self.open_dataset, [given])
        linked_projects.assert_not_called()
        self.assertIn(
            Literal("Given keyword", lang="en"), graph.objects(node, DCAT.keyword)
        )
        self.assertNotIn(
            Literal("Cohort", lang="en"), graph.objects(node, DCAT.keyword)
        )

    def test_optional_properties_omitted_without_settings(self):
        graph = self.build(MINIMAL_SETTINGS)
        node = self.dataset_node(graph)
        distribution = graph.value(node, DCAT.distribution)
        self.assertIsNone(graph.value(node, DCAT.theme))
        self.assertIsNone(graph.value(node, DCTERMS.language))
        self.assertIsNone(graph.value(distribution, DCTERMS.license))
        self.assertIsNone(graph.value(graph.value(node, DCAT.contactPoint), VCARD.fn))

    def test_conforms_with_full_settings(self):
        assert_conforms_to_dcat_ap_lu(self.build(FULL_SETTINGS))

    def test_conforms_with_minimal_settings(self):
        assert_conforms_to_dcat_ap_lu(self.build(MINIMAL_SETTINGS))

    def test_conforms_with_bare_dataset(self):
        dataset = Dataset(title="Bare open dataset", entity_id="bare")
        dataset.dataset_link_href = "https://data.example.org/bare"
        dataset.set_computed_values()
        assert_conforms_to_dcat_ap_lu(self.build(MINIMAL_SETTINGS, dataset))

    def test_every_serialization_parses_back_and_conforms(self):
        with patch.dict(app.config, dict(UNSET_SETTINGS, **FULL_SETTINGS)):
            with app.test_request_context():
                exporter = DCATAPLUExporter()
                expected = exporter.build_graph(self.open_dataset)
                for format_name, rdflib_format in [
                    ("turtle", "turtle"),
                    ("jsonld", "json-ld"),
                    ("rdfxml", "xml"),
                ]:
                    with self.subTest(format_name):
                        text = exporter.serialize(self.open_dataset, format_name)
                        graph = Graph().parse(data=text, format=rdflib_format)
                        self.assertEqual(len(expected), len(graph))
                        assert_conforms_to_dcat_ap_lu(graph)

    def test_refuses_controlled_dataset(self):
        with self.assertRaises(UnsupportedEntityException):
            self.build(MINIMAL_SETTINGS, self.controlled_dataset)

    def test_refuses_other_entities(self):
        self.assertFalse(DCATAPLUExporter.accepts(Project(title="P", entity_id="p")))
        self.assertTrue(DCATAPLUExporter.accepts(self.open_dataset))
        self.assertFalse(DCATAPLUExporter.accepts(self.controlled_dataset))

    def test_is_configured(self):
        with patch.dict(app.config, MINIMAL_SETTINGS):
            self.assertTrue(DCATAPLUExporter.is_configured(app))
        with patch.dict(
            app.config, dict(MINIMAL_SETTINGS, EXPORT_DCAT_AP_LU_PUBLISHER_URI=None)
        ):
            self.assertFalse(DCATAPLUExporter.is_configured(app))

    def test_plain_dcat_ap_reads_its_own_settings(self):
        plain_settings = {
            name.replace("EXPORT_DCAT_AP_LU_", "EXPORT_DCAT_AP_"): value
            for name, value in FULL_SETTINGS.items()
        }
        with patch.dict(app.config, plain_settings):
            self.assertTrue(DCATAPExporter.is_configured(app))
            self.assertFalse(DCATAPLUExporter.is_configured(app))
            with app.test_request_context():
                plain_graph = DCATAPExporter().build_graph(self.open_dataset)
        self.assertTrue(isomorphic(self.build(FULL_SETTINGS), plain_graph))
        self.assertNotIn("luxembourg", plain_graph.serialize(format="turtle").lower())
        assert_conforms_to_dcat_ap_lu(plain_graph)

    def test_plain_dcat_ap_refusal_names_its_profile(self):
        with patch.dict(app.config, MINIMAL_SETTINGS):
            with app.test_request_context():
                with self.assertRaisesRegex(
                    UnsupportedEntityException, "^DCAT-AP export"
                ):
                    DCATAPExporter().build_graph(self.controlled_dataset)


class TestDCATAPLUHelpers(BaseTest):
    def test_parse_byte_size(self):
        self.assertEqual(600 * 10**9, parse_byte_size("600 GB"))
        self.assertEqual(int(1.5 * 2**40), parse_byte_size("1.5 TiB"))
        self.assertEqual(12, parse_byte_size("12 bytes"))
        self.assertIsNone(parse_byte_size("122"))
        self.assertIsNone(parse_byte_size("about 3 TB"))
        self.assertIsNone(parse_byte_size(None))

    def test_unique_ignoring_case(self):
        self.assertEqual(
            ["Genomics", "RNA"],
            unique_ignoring_case(["Genomics", " genomics ", "", "RNA"]),
        )

    def test_upstream_shape_defects_still_present(self):
        """
        When this fails, the profile fixed its shapes: drop the matching correction
        in datacatalog/exporter/dcat_ap_lu_validation.py and its line in
        datacatalog/exporter/shapes/README.md.
        """
        shapes = load_original_shapes()
        for shape in IRI_PROPERTY_SHAPES:
            with self.subTest(str(shape)):
                self.assertIn((shape, SH.datatype, RDFS.Resource), shapes)
        self.assertIn((THEME_TAXONOMY_SHAPE, SH["class"], SKOS.Concept), shapes)
