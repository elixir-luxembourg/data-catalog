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
datacatalog.models.json_ld
--------------------------

Helpers shared by the entities to build their schema.org / Bioschemas JSON-LD
representation as a python dict. Templates serialise the dict with the `tojson`
filter, which always produces valid JSON that is safe inside a <script> tag.
"""

from datetime import datetime
from typing import Any, Iterable, List, Optional

from flask import url_for

from .. import app

SCHEMA_CONTEXT = "https://schema.org"
CONFORMS_TO = "http://purl.org/dc/terms/conformsTo"


def conforms_to(profile_url: str) -> dict:
    """Reference to the Bioschemas (or schema.org) profile a JSON-LD object follows."""
    return {"@id": profile_url, "@type": "CreativeWork"}


def entity_url(entity_name: str, entity_id: str) -> str:
    """Absolute URL of the details page of an entity."""
    return url_for(
        "entity_details",
        entity_name=entity_name,
        entity_id=entity_id,
        _external=True,
    )


def data_catalog() -> dict:
    """The catalogue itself, as a schema.org DataCatalog."""
    return {
        "@type": "DataCatalog",
        "name": app.config.get("TITLE", "Data Catalogue"),
        "url": app.config.get("BASE_URL") or url_for("home", _external=True),
    }


def identifier(entity_id: str, former_ids: Optional[Iterable[str]]) -> Any:
    """
    The entity's identifier, or a list starting with it followed by its former
    identifiers (a search on a former id finds the entity too).
    """
    former = [
        former_id
        for former_id in (former_ids or [])
        if former_id and former_id != entity_id
    ]
    return [entity_id, *former] if former else entity_id


def iso_date(value: Optional[datetime]) -> Optional[str]:
    """ISO 8601 date (YYYY-MM-DD) or None."""
    if not value:
        return None
    return value.strftime("%Y-%m-%d")


def flatten_keywords(groups: Iterable[Any]) -> List[str]:
    """
    Flattens a list of keyword groups (lists of strings, strings or None) into a list
    of unique non-empty strings, preserving their order.
    """
    keywords = {}
    for group in groups:
        if not group:
            continue
        values = group if isinstance(group, (list, tuple, set)) else [group]
        for value in values:
            if value is not None and str(value).strip():
                keywords[str(value).strip()] = None
    return list(keywords)


def without_empty_values(json_ld: dict) -> dict:
    """Drops the properties that have no value, so that only real metadata is published."""
    return {
        key: value for key, value in json_ld.items() if value not in (None, "", [], {})
    }
