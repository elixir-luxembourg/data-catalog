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

"""
 datacatalog.exporter.dcat_ap_lu_exporter
 -------------------

Export of a dataset record to DCAT-AP (https://semiceu.github.io/DCAT-AP/), or
to DCAT-AP-LU, its Luxembourg profile (https://mindig_lu.gitlab.io/DCAT-AP-LU/),
as an RDF graph. Both produce the same graph, which uses only DCAT-AP classes
and properties; each one reads its own settings.

Only open access datasets are exported: a controlled access dataset belongs to
the Data Governance Act context, where the profile requires a data protection
type that the catalogue does not record yet.

Everything specific to an instance (publisher, contact point, language,
themes, licence) comes from the settings: EXPORT_DCAT_AP_* for DCAT-AP,
EXPORT_DCAT_AP_LU_* for DCAT-AP-LU.
"""

import logging
import re
from typing import Iterable, List, Optional

from flask import Flask, url_for
from rdflib import BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCAT, DCTERMS, FOAF, RDF, RDFS, SKOS, XSD

from .. import app
from ..models.dataset import Dataset
from ..models.project import Project
from ..models.study import Study

logger = logging.getLogger(__name__)

SPDX = Namespace("http://spdx.org/rdf/terms#")
VCARD = Namespace("http://www.w3.org/2006/vcard/ns#")

EU_AUTHORITY = "http://publications.europa.eu/resource/authority/"
ACCESS_RIGHT = Namespace(EU_AUTHORITY + "access-right/")
LANGUAGE = Namespace(EU_AUTHORITY + "language/")
DATA_THEME = Namespace(EU_AUTHORITY + "data-theme/")

# English labels of the EU data theme vocabulary, skos:Concept requiring a prefLabel
DATA_THEME_LABELS = {
    "AGRI": "Agriculture, fisheries, forestry and food",
    "ECON": "Economy and finance",
    "EDUC": "Education, culture and sport",
    "ENER": "Energy",
    "ENVI": "Environment",
    "GOVE": "Government and public sector",
    "HEAL": "Health",
    "INTR": "International issues",
    "JUST": "Justice, legal system and public safety",
    "OP_DATPRO": "Provisional data",
    "REGI": "Regions and cities",
    "SOCI": "Population and society",
    "TECH": "Science and technology",
    "TRAN": "Transport",
}

CHECKSUM_ALGORITHMS = {
    "md5": SPDX.checksumAlgorithm_md5,
    "sha1": SPDX.checksumAlgorithm_sha1,
    "sha224": SPDX.checksumAlgorithm_sha224,
    "sha256": SPDX.checksumAlgorithm_sha256,
    "sha384": SPDX.checksumAlgorithm_sha384,
    "sha512": SPDX.checksumAlgorithm_sha512,
}

SIZE_UNITS = {
    "b": 1,
    "byte": 1,
    "bytes": 1,
    "kb": 10**3,
    "mb": 10**6,
    "gb": 10**9,
    "tb": 10**12,
    "pb": 10**15,
    "kib": 2**10,
    "mib": 2**20,
    "gib": 2**30,
    "tib": 2**40,
    "pib": 2**50,
}

RDFLIB_FORMATS = {"turtle": "turtle", "jsonld": "json-ld", "rdfxml": "pretty-xml"}

# settings without which no valid record can be produced, after the prefix
# of the exporter's settings
REQUIRED_SETTINGS = (
    "PUBLISHER_URI",
    "PUBLISHER_NAME",
    "CONTACT_POINT_EMAIL",
)


class UnsupportedEntityException(Exception):
    """
    When an entity cannot be described with DCAT-AP
    """


class DCATAPExporter:
    """
    Builds the DCAT-AP graph of an open access dataset.
    """

    profile_name = "DCAT-AP"
    settings_prefix = "EXPORT_DCAT_AP_"

    def __init__(self, config: Optional[dict] = None) -> None:
        """
        @param config: the settings to read, the application's by default
        """
        self.config = config if config is not None else app.config

    @staticmethod
    def accepts(entity) -> bool:
        """
        Whether the entity is an open access dataset
        """
        if not isinstance(entity, Dataset):
            return False
        if entity.access_mode is not None:
            return entity.access_mode == "Open"
        return bool(entity.dataset_link_href)

    @classmethod
    def is_configured(cls, flask_app: Flask) -> bool:
        """
        Whether the settings a valid record needs are all set
        """
        return all(
            flask_app.config.get(cls.settings_prefix + name)
            for name in REQUIRED_SETTINGS
        )

    def setting(self, name: str):
        """
        The value of one of the exporter's settings, None when it is not set
        @param name: the setting's name after the prefix, such as "LANGUAGE"
        """
        return self.config.get(self.settings_prefix + name)

    def serialize(self, dataset: Dataset, format_name: str) -> str:
        """
        The record as text, in one of the formats of RDFLIB_FORMATS
        """
        return self.build_graph(dataset).serialize(
            format=RDFLIB_FORMATS[format_name], auto_compact=True
        )

    def build_graph(self, dataset: Dataset) -> Graph:
        """
        The DCAT-AP graph of an open access dataset.
        Every object node is typed, as the profile's SHACL shapes check classes
        on the data alone.
        @raise UnsupportedEntityException: when the entity is not an open access dataset
        """
        graph = new_graph()
        self.add_dataset(graph, dataset)
        return graph

    def add_dataset(
        self,
        graph: Graph,
        dataset: Dataset,
        projects: Optional[List[Project]] = None,
    ) -> URIRef:
        """
        Add the nodes of an open access dataset and of its distribution to a graph.
        @param graph: the graph to add to
        @param dataset: the dataset to describe
        @param projects: the projects the dataset belongs to, looked up in solr when not given
        @return: the dataset node
        @raise UnsupportedEntityException: when the entity is not an open access dataset
        """
        if not self.accepts(dataset):
            raise UnsupportedEntityException(
                f"{self.profile_name} export is only available for open access datasets"
            )
        page_url = URIRef(
            url_for(
                "entity_details",
                entity_name="dataset",
                entity_id=dataset.id,
                _external=True,
            )
        )
        # hash IRIs keep the dataset, its distribution and the page apart while
        # resolving to the page
        node = URIRef(page_url + "#dataset")
        graph.add((node, RDF.type, DCAT.Dataset))
        graph.add((node, DCTERMS.title, Literal(dataset.title, lang="en")))
        graph.add(
            (
                node,
                DCTERMS.description,
                Literal(dataset.description or dataset.title, lang="en"),
            )
        )
        graph.add((node, DCTERMS.identifier, Literal(dataset.id)))
        graph.add((node, DCAT.landingPage, page_url))
        graph.add((page_url, RDF.type, FOAF.Document))
        issued = dataset.released_on or dataset.dataset_created
        if issued:
            graph.add((node, DCTERMS.issued, Literal(issued.date(), datatype=XSD.date)))
        if dataset.dataset_modified:
            graph.add(
                (
                    node,
                    DCTERMS.modified,
                    Literal(dataset.dataset_modified.date(), datatype=XSD.date),
                )
            )
        for keyword in self.keywords(dataset, projects):
            graph.add((node, DCAT.keyword, Literal(keyword, lang="en")))
        for theme in self.themes(graph):
            graph.add((node, DCAT.theme, theme))
        language = self.language(graph)
        if language is not None:
            graph.add((node, DCTERMS.language, language))
        graph.add((node, DCAT.contactPoint, self.contact_point(graph)))
        graph.add((node, DCTERMS.publisher, self.publisher(graph)))
        access_rights = ACCESS_RIGHT.PUBLIC
        graph.add((access_rights, RDF.type, DCTERMS.RightsStatement))
        graph.add((node, DCTERMS.accessRights, access_rights))
        graph.add(
            (node, DCAT.distribution, self.distribution(graph, dataset, language))
        )
        return node

    def distribution(
        self, graph: Graph, dataset: Dataset, language: Optional[URIRef]
    ) -> URIRef:
        page_url = url_for(
            "entity_details",
            entity_name="dataset",
            entity_id=dataset.id,
            _external=True,
        )
        node = URIRef(page_url + "#distribution")
        graph.add((node, RDF.type, DCAT.Distribution))
        graph.add((node, DCTERMS.title, Literal(dataset.title, lang="en")))
        if dataset.description:
            graph.add(
                (node, DCTERMS.description, Literal(dataset.description, lang="en"))
            )
        graph.add((node, DCAT.accessURL, URIRef(page_url)))
        if language is not None:
            graph.add((node, DCTERMS.language, language))
        rights = BNode()
        graph.add((rights, RDF.type, DCTERMS.RightsStatement))
        graph.add((rights, RDFS.label, Literal("Open access", lang="en")))
        graph.add((node, DCTERMS.rights, rights))
        license_uri = self.setting("LICENSE")
        if license_uri:
            graph.add((URIRef(license_uri), RDF.type, DCTERMS.LicenseDocument))
            graph.add((node, DCTERMS.license, URIRef(license_uri)))
        byte_size = parse_byte_size(dataset.size)
        if byte_size is not None:
            graph.add(
                (
                    node,
                    DCAT.byteSize,
                    Literal(byte_size, datatype=XSD.nonNegativeInteger),
                )
            )
        algorithm = CHECKSUM_ALGORITHMS.get(
            re.sub(r"[^a-z0-9]", "", (dataset.checksum_algorithm or "").lower())
        )
        if dataset.checksum and algorithm is not None:
            checksum = BNode()
            graph.add((checksum, RDF.type, SPDX.Checksum))
            graph.add((checksum, SPDX.algorithm, algorithm))
            graph.add(
                (
                    checksum,
                    SPDX.checksumValue,
                    Literal(dataset.checksum.lower(), datatype=XSD.hexBinary),
                )
            )
            graph.add((node, SPDX.checksum, checksum))
        return node

    def publisher(self, graph: Graph) -> URIRef:
        node = URIRef(self.setting("PUBLISHER_URI"))
        graph.add((node, RDF.type, FOAF.Agent))
        graph.add((node, RDF.type, FOAF.Organization))
        graph.add(
            (
                node,
                FOAF.name,
                Literal(self.setting("PUBLISHER_NAME"), lang="en"),
            )
        )
        return node

    def contact_point(self, graph: Graph) -> BNode:
        node = BNode()
        graph.add((node, RDF.type, VCARD.Kind))
        graph.add((node, RDF.type, VCARD.Organization))
        email = self.setting("CONTACT_POINT_EMAIL")
        graph.add((node, VCARD.hasEmail, URIRef(f"mailto:{email}")))
        name = self.setting("CONTACT_POINT_NAME")
        if name:
            graph.add((node, VCARD.fn, Literal(name, lang="en")))
        return node

    def language(self, graph: Graph) -> Optional[URIRef]:
        code = self.setting("LANGUAGE")
        if not code:
            return None
        node = LANGUAGE[code]
        graph.add((node, RDF.type, DCTERMS.LinguisticSystem))
        return node

    def themes(self, graph: Graph) -> List[URIRef]:
        themes = []
        for code in self.setting("THEMES") or []:
            label = DATA_THEME_LABELS.get(code)
            if label is None:
                logger.warning("Unknown EU data theme %s, ignored", code)
                continue
            node = DATA_THEME[code]
            graph.add((node, RDF.type, SKOS.Concept))
            graph.add((node, SKOS.prefLabel, Literal(label, lang="en")))
            themes.append(node)
        return themes

    @staticmethod
    def keywords(
        dataset: Dataset, projects: Optional[List[Project]] = None
    ) -> List[str]:
        """
        The keywords of the projects the dataset belongs to, directly or through
        a study, followed by the dataset's diseases and data types, without
        duplicates (ignoring case), in that order.
        @param projects: the projects the dataset belongs to, looked up in solr when not given
        """
        if projects is None:
            projects = linked_projects(dataset)
        values = [keyword for project in projects for keyword in project.keywords or []]
        values += list(dataset.disease or []) + list(dataset.data_types or [])
        return unique_ignoring_case(values)


def new_graph() -> Graph:
    """
    An empty graph with the prefixes of the profile bound
    """
    graph = Graph()
    graph.bind("dcat", DCAT)
    graph.bind("dct", DCTERMS)
    graph.bind("foaf", FOAF)
    graph.bind("vcard", VCARD)
    graph.bind("skos", SKOS)
    graph.bind("spdx", SPDX)
    return graph


class DCATAPLUExporter(DCATAPExporter):
    """
    Builds the DCAT-AP-LU graph of an open access dataset: the DCAT-AP graph,
    from the EXPORT_DCAT_AP_LU_* settings.
    """

    profile_name = "DCAT-AP-LU"
    settings_prefix = "EXPORT_DCAT_AP_LU_"


def linked_projects(dataset: Dataset) -> List[Project]:
    projects = Project.query.search_holding_entities(
        target_entity_id=dataset.id,
        field_name="datasets",
        source_entity_type="project",
    ).entities
    studies = Study.query.search_holding_entities(
        target_entity_id=dataset.id,
        field_name="datasets",
        source_entity_type="study",
    ).entities
    for study in studies:
        projects += Project.query.search_holding_entities(
            target_entity_id=study.id,
            field_name="studies",
            source_entity_type="project",
        ).entities
    unique_projects = {project.id: project for project in projects}
    return list(unique_projects.values())


def unique_ignoring_case(values: Iterable[str]) -> List[str]:
    seen = set()
    result = []
    for value in values:
        if not value or not value.strip():
            continue
        key = value.strip().casefold()
        if key not in seen:
            seen.add(key)
            result.append(value.strip())
    return result


def parse_byte_size(size) -> Optional[int]:
    """
    The number of bytes of a size such as "600 GB" or "1.5 TiB", None when it
    cannot be read or has no unit.
    """
    if size is None:
        return None
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([A-Za-z]*)\s*", str(size))
    if not match:
        return None
    number, unit = match.groups()
    multiplier = SIZE_UNITS.get(unit.lower())
    if multiplier is None:
        return None
    return int(float(number) * multiplier)
