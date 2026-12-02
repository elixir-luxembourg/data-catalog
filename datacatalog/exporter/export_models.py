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
 datacatalog.exporter.export_models
 -------------------

The metadata models an entity can be exported to, with the serialization
formats each one offers. The registry drives both the export route and the
"Export record metadata" dialog. The models offered by an instance are listed
in the EXPORT_MODELS setting.
"""

import json
import logging
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from flask import Flask
from solrorm import SolrEntity

from .dats_exporter import DATSExporter
from .dcat_ap_lu_exporter import DCATAPExporter, DCATAPLUExporter

logger = logging.getLogger(__name__)

DEFAULT_EXPORT_MODELS = ["dats"]


@dataclass(frozen=True)
class SerializationFormat:
    name: str
    label: str
    mimetype: str
    extension: str


@dataclass(frozen=True)
class ExportModel:
    name: str
    label: str
    hint: str
    # where the model's specification is published
    specification_url: str
    entity_names: tuple
    formats: tuple
    # renders an entity in one of the model's formats
    render: Callable[[SolrEntity, str], str]
    # whether a given entity can be described with this model
    accepts: Callable[[SolrEntity], bool] = lambda entity: True
    # whether the instance settings allow this model to be offered
    is_configured: Callable[[Flask], bool] = lambda flask_app: True

    @property
    def default_format(self) -> SerializationFormat:
        return self.formats[0]

    def get_format(self, format_name: str) -> Optional[SerializationFormat]:
        return next((f for f in self.formats if f.name == format_name), None)

    def supports(self, entity_name: str, entity: SolrEntity) -> bool:
        return entity_name in self.entity_names and self.accepts(entity)


def _render_dats(entity: SolrEntity, format_name: str) -> str:
    return json.dumps(DATSExporter().export_dats_entity(entity), indent=2)


def _render_dcat_ap(entity: SolrEntity, format_name: str) -> str:
    return DCATAPExporter().serialize(entity, format_name)


def _render_dcat_ap_lu(entity: SolrEntity, format_name: str) -> str:
    return DCATAPLUExporter().serialize(entity, format_name)


RDF_FORMATS = (
    SerializationFormat("turtle", "Turtle", "text/turtle", "ttl"),
    SerializationFormat("jsonld", "JSON-LD", "application/ld+json", "jsonld"),
    SerializationFormat("rdfxml", "RDF/XML", "application/rdf+xml", "rdf"),
)


EXPORT_MODELS: Dict[str, ExportModel] = {
    "dats": ExportModel(
        name="dats",
        label="DATS",
        hint="The catalogue's native model, with all fields.",
        specification_url="https://github.com/datatagsuite",
        entity_names=("dataset", "study", "project"),
        formats=(SerializationFormat("json", "JSON", "application/json", "json"),),
        render=_render_dats,
    ),
    "dcat-ap": ExportModel(
        name="dcat-ap",
        label="DCAT-AP",
        hint="The European application profile of DCAT, for open data portals "
        "such as data.europa.eu.",
        specification_url="https://semiceu.github.io/DCAT-AP/",
        entity_names=("dataset",),
        formats=RDF_FORMATS,
        render=_render_dcat_ap,
        accepts=DCATAPExporter.accepts,
        is_configured=DCATAPExporter.is_configured,
    ),
    "dcat-ap-lu": ExportModel(
        name="dcat-ap-lu",
        label="DCAT-AP-LU",
        hint="The Luxembourg profile of DCAT-AP, for national open data portals "
        "such as data.public.lu.",
        specification_url="https://mindig_lu.gitlab.io/DCAT-AP-LU/",
        entity_names=("dataset",),
        formats=RDF_FORMATS,
        render=_render_dcat_ap_lu,
        accepts=DCATAPLUExporter.accepts,
        is_configured=DCATAPLUExporter.is_configured,
    ),
}


def enabled_export_models(flask_app: Flask) -> List[ExportModel]:
    """
    The models listed in the EXPORT_MODELS setting that the instance is configured for.
    Unknown names are ignored.
    """
    names = flask_app.config.get("EXPORT_MODELS", DEFAULT_EXPORT_MODELS)
    return [
        EXPORT_MODELS[name]
        for name in names
        if name in EXPORT_MODELS and EXPORT_MODELS[name].is_configured(flask_app)
    ]


def export_models_for(
    flask_app: Flask, entity_name: str, entity: SolrEntity
) -> List[ExportModel]:
    """
    The enabled models that can describe this entity.
    """
    return [
        model
        for model in enabled_export_models(flask_app)
        if model.supports(entity_name, entity)
    ]


def warn_about_incomplete_export_settings(flask_app: Flask) -> None:
    """
    Log a warning for each model listed in EXPORT_MODELS that cannot be offered,
    either because it is unknown or because its settings are incomplete.
    """
    names = flask_app.config.get("EXPORT_MODELS", DEFAULT_EXPORT_MODELS)
    for name in names:
        model = EXPORT_MODELS.get(name)
        if model is None:
            logger.warning("Unknown export model %s in EXPORT_MODELS, ignored", name)
        elif not model.is_configured(flask_app):
            logger.warning(
                "Export model %s is listed in EXPORT_MODELS but its settings are "
                "incomplete, it will not be offered",
                name,
            )
