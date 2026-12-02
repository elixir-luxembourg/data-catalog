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
 datacatalog.exporter.dcat_ap_lu_catalog
 -------------------

The whole catalogue as one DCAT-AP-LU or plain DCAT-AP document, for the
harvesters of open data portals such as data.public.lu. Each dataset is
described with the same mapping as the record export of the profile; only open
access datasets are listed.

The catalogue follows the first profile of CATALOG_MODELS that is offered and
configured: DCAT-AP-LU, else DCAT-AP. Its title and description come from the
profile's CATALOG_* settings (EXPORT_DCAT_AP_LU_CATALOG_TITLE or
EXPORT_DCAT_AP_CATALOG_TITLE...), its publisher, language and themes from the
record export's settings.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Type

from flask import Flask
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCAT, DCTERMS, FOAF, RDF, SKOS, XSD

from .. import app
from ..models.dataset import Dataset
from ..models.project import Project
from ..models.study import Study
from .dcat_ap_lu_exporter import (
    DATA_THEME,
    DCATAPExporter,
    DCATAPLUExporter,
    new_graph,
)
from .export_models import DEFAULT_EXPORT_MODELS, enabled_export_models

logger = logging.getLogger(__name__)

DCAT_AP_LU_MODEL = "dcat-ap-lu"
DCAT_AP_MODEL = "dcat-ap"

# the profiles the catalogue can follow, by export model, the preferred first
CATALOG_MODELS: Dict[str, Type[DCATAPExporter]] = {
    DCAT_AP_LU_MODEL: DCATAPLUExporter,
    DCAT_AP_MODEL: DCATAPExporter,
}

# settings without which no valid catalogue can be produced, on top of the
# record export's, after the prefix of the profile's settings
CATALOG_REQUIRED_SETTINGS = (
    "CATALOG_TITLE",
    "CATALOG_DESCRIPTION",
)

DATA_THEME_SCHEME = URIRef(str(DATA_THEME).rstrip("/"))


def missing_catalog_settings(
    flask_app: Flask, exporter_class: Type[DCATAPExporter]
) -> List[str]:
    """
    The names of the catalogue settings of a profile that are not set
    """
    names = [
        exporter_class.settings_prefix + suffix for suffix in CATALOG_REQUIRED_SETTINGS
    ]
    return [name for name in names if not flask_app.config.get(name)]


def catalog_model(flask_app: Flask) -> Optional[str]:
    """
    The export model the catalogue follows: the first of CATALOG_MODELS that is
    offered, with its record and catalogue settings all set; None when there is
    none, the catalogue is then not published
    """
    enabled = {model.name for model in enabled_export_models(flask_app)}
    for name, exporter_class in CATALOG_MODELS.items():
        if name in enabled and not missing_catalog_settings(flask_app, exporter_class):
            return name
    return None


def is_catalog_enabled(flask_app: Flask) -> bool:
    """
    Whether the catalogue is published
    """
    return catalog_model(flask_app) is not None


def catalog_profile_name(flask_app: Flask) -> Optional[str]:
    """
    The name of the profile the catalogue follows ("DCAT-AP-LU", "DCAT-AP"),
    None when it is not published
    """
    name = catalog_model(flask_app)
    return CATALOG_MODELS[name].profile_name if name is not None else None


def warn_about_incomplete_catalog_settings(flask_app: Flask) -> None:
    """
    Log a warning when a DCAT-AP model is listed in EXPORT_MODELS but no
    catalogue is published for lack of its catalogue settings, the catalogue
    then answering 404
    """
    if is_catalog_enabled(flask_app):
        return
    names = flask_app.config.get("EXPORT_MODELS", DEFAULT_EXPORT_MODELS)
    for name, exporter_class in CATALOG_MODELS.items():
        missing = missing_catalog_settings(flask_app, exporter_class)
        if name in names and missing:
            logger.warning(
                "The %s catalogue is not published, settings missing: %s",
                exporter_class.profile_name,
                ", ".join(missing),
            )


@dataclass
class CatalogContent:
    """
    What the catalogue document is built from, read from solr
    """

    datasets: List[Dataset]
    # projects each dataset belongs to, directly or through a study, by dataset id
    projects_by_dataset: Dict[str, List[Project]]
    # latest change of the records the document is built from
    last_modified: Optional[datetime]


def read_catalog_content() -> CatalogContent:
    """
    Read the open access datasets and the projects and studies linking them,
    each in pages, with three solr queries in all.
    """
    datasets = [
        dataset for dataset in Dataset.query.all() if DCATAPLUExporter.accepts(dataset)
    ]
    projects = list(Project.query.all())
    studies = list(Study.query.all())

    projects_by_study: Dict[str, List[Project]] = {}
    projects_by_dataset: Dict[str, Dict[str, Project]] = {}
    for project in projects:
        for study_id in project.studies or []:
            projects_by_study.setdefault(study_id, []).append(project)
        for dataset_id in project.datasets or []:
            projects_by_dataset.setdefault(dataset_id, {})[project.id] = project
    for study in studies:
        for dataset_id in study.datasets or []:
            for project in projects_by_study.get(study.id, []):
                projects_by_dataset.setdefault(dataset_id, {})[project.id] = project

    records = datasets + projects + studies
    modification_dates = [
        as_utc(record.modified) for record in records if record.modified
    ]
    return CatalogContent(
        datasets=datasets,
        projects_by_dataset={
            dataset_id: list(linked.values())
            for dataset_id, linked in projects_by_dataset.items()
        },
        last_modified=max(modification_dates) if modification_dates else None,
    )


def as_utc(value: datetime) -> datetime:
    """
    The date as an aware UTC datetime. Solr dates are read without a time zone and
    hold the local time the entity was saved at (C{datetime.now()}), so a naive
    date is taken as local time.
    """
    return value.astimezone(timezone.utc)


class DCATAPCatalogExporter:
    """
    Builds the DCAT-AP graph of the catalogue.
    """

    record_exporter_class: Type[DCATAPExporter] = DCATAPExporter

    def __init__(self, config: Optional[dict] = None) -> None:
        """
        @param config: the settings to read, the application's by default
        """
        self.config = config if config is not None else app.config
        self.record_exporter = self.record_exporter_class(self.config)

    def build_catalog(
        self, content: CatalogContent, catalog_url: str, homepage_url: str
    ) -> Graph:
        """
        The catalogue node, with its mandatory and recommended properties, and
        one dataset node per open access dataset.
        @param content: the datasets to list and the projects they belong to
        @param catalog_url: the address the catalogue is served at
        @param homepage_url: the catalogue's home page
        """
        graph = new_graph()
        node = URIRef(catalog_url + "#catalog")
        graph.add((node, RDF.type, DCAT.Catalog))
        graph.add(
            (
                node,
                DCTERMS.title,
                Literal(self.record_exporter.setting("CATALOG_TITLE"), lang="en"),
            )
        )
        graph.add(
            (
                node,
                DCTERMS.description,
                Literal(self.record_exporter.setting("CATALOG_DESCRIPTION"), lang="en"),
            )
        )
        graph.add((node, DCTERMS.publisher, self.record_exporter.publisher(graph)))
        homepage = URIRef(homepage_url)
        graph.add((homepage, RDF.type, FOAF.Document))
        graph.add((node, FOAF.homepage, homepage))
        language = self.record_exporter.language(graph)
        if language is not None:
            graph.add((node, DCTERMS.language, language))
        if self.record_exporter.themes(graph):
            graph.add((DATA_THEME_SCHEME, RDF.type, SKOS.ConceptScheme))
            graph.add(
                (DATA_THEME_SCHEME, DCTERMS.title, Literal("Data theme", lang="en"))
            )
            graph.add((node, DCAT.themeTaxonomy, DATA_THEME_SCHEME))

        latest_change = None
        for dataset in content.datasets:
            dataset_node = self.record_exporter.add_dataset(
                graph, dataset, content.projects_by_dataset.get(dataset.id, [])
            )
            graph.add((node, DCAT.dataset, dataset_node))
            if dataset.dataset_modified and (
                latest_change is None or dataset.dataset_modified > latest_change
            ):
                latest_change = dataset.dataset_modified
        if latest_change is not None:
            graph.add(
                (
                    node,
                    DCTERMS.modified,
                    Literal(latest_change.date(), datatype=XSD.date),
                )
            )
        return graph


class DCATAPLUCatalogExporter(DCATAPCatalogExporter):
    """
    Builds the DCAT-AP-LU graph of the catalogue, from the EXPORT_DCAT_AP_LU_* settings.
    """

    record_exporter_class = DCATAPLUExporter


CATALOG_EXPORTERS: Dict[str, Type[DCATAPCatalogExporter]] = {
    DCAT_AP_LU_MODEL: DCATAPLUCatalogExporter,
    DCAT_AP_MODEL: DCATAPCatalogExporter,
}
