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
    datacatalog.models.project
    -------------------

   Module containing the Project entity

@deprecated - fields moved to Project entity


"""

import logging
import re

from . import EntityWithSlugs
from . import json_ld
from .contact import Contact
from solrorm import (
    SolrAutomaticQuery,
    SolrDateTimeField,
    SolrEntity,
    SolrField,
    SolrForeignKeyField,
    SolrJsonField,
    SolrTextField,
)

logger = logging.getLogger(__name__)

# e.g. "IMI1 - Call 8 (Grant number 115582)"; the grant number can be empty
FUNDED_BY_PATTERN = re.compile(
    r"^(?P<funder>.*?)\s*\(Grant(?:\s+number\b)?\s*(?P<identifier>[^)]*)\)\s*$"
)


class Project(SolrEntity, EntityWithSlugs):
    """
    Project entity, subclass of SolrEntity
    """

    # specifies the list of compatibles connectors
    COMPATIBLE_CONNECTORS = ["Json", "Dats", "Geo", "Daisy"]
    query_class = SolrAutomaticQuery
    id = SolrField("id")
    # indexed so that a search on a former id finds the entity
    former_ids = SolrField("former_ids", multivalued=True)
    business_fax_number = SolrField("business_fax_number", indexed=False)
    datasets = SolrForeignKeyField(
        "datasets",
        entity_name="dataset",
        multivalued=True,
        reversed_by="project",
        reversed_multiple=False,
    )
    datasets_metadata = SolrField("datasets_metadata", multivalued=True)
    description = SolrTextField("description")
    display_name = SolrField("display_name")
    end_date = SolrDateTimeField("end_date")
    contact_title = SolrField("contact_title", indexed=False)
    funded_by = SolrField("funded_by")
    keywords = SolrField("keywords", multivalued=True)
    project_name = SolrField("project_name")
    reference_publications = SolrField(
        "reference_publications", indexed=False, multivalued=True
    )
    contacts = SolrJsonField("contacts", multivalued=True, indexed=False, model=Contact)
    start_date = SolrDateTimeField("start_date")
    studies = SolrForeignKeyField(
        "studies",
        entity_name="study",
        multivalued=True,
        reversed_by="project",
        reversed_multiple=False,
    )
    studies_metadata = SolrField("studies_metadata", multivalued=True)
    title = SolrField("title")
    types = SolrField("types", multivalued=True)
    website = SolrField("website", indexed=False)
    filename = SolrField("filename", multivalued=False)

    fair_evaluation = SolrField("fair_evaluation")

    def __init__(self, title: str = None, entity_id: str = None) -> None:
        """
        Initialize a new Project instance with title and entity_id
        @param title: title of the Project
        @param entity_id:  id of the Project
        """
        super().__init__(entity_id)
        self.title = title

    def get_json_ld_funding(self):
        """
        schema.org Grant built from the funded_by text
        ("<funder> (Grant number <identifier>)"), or None.
        """
        if not self.funded_by:
            return None
        match = FUNDED_BY_PATTERN.match(self.funded_by)
        if not match:
            return {"@type": "Grant", "name": self.funded_by}
        grant = {
            "@type": "Grant",
            "funder": {"@type": "Organization", "name": match.group("funder")},
        }
        identifier = match.group("identifier").strip()
        if identifier:
            grant["identifier"] = identifier
        return grant

    def to_json_ld(self) -> dict:
        """
        schema.org Project, serialised in the project page.
        Only the properties the project has values for are included.
        @return: JSON-LD as a dict
        """
        url = json_ld.entity_url("project", self.id)
        return json_ld.without_empty_values(
            {
                "@context": json_ld.SCHEMA_CONTEXT,
                "@type": "Project",
                "@id": url,
                json_ld.CONFORMS_TO: json_ld.conforms_to("https://schema.org/Project"),
                "name": self.title,
                "description": self.description,
                "alternateName": self.project_name
                if self.project_name != self.title
                else None,
                "identifier": json_ld.identifier(self.id, self.former_ids),
                "url": url,
                "sameAs": self.website,
                "keywords": json_ld.flatten_keywords([self.keywords]),
                "foundingDate": json_ld.iso_date(self.start_date),
                "dissolutionDate": json_ld.iso_date(self.end_date),
                "funding": self.get_json_ld_funding(),
            }
        )

    def to_api_dict(self):
        default = super().to_api_dict()
        if default["contacts"]:
            for count, contact in enumerate(default["contacts"]):
                default["contacts"][count] = contact.to_json()
        return default
