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
 datacatalog.models.dataset
 -------------------

Module containing the Dataset entity


"""

import logging
from collections import defaultdict
from dataclasses import dataclass, field, InitVar

from . import EntityWithSlugs
from . import json_ld
from .. import app, DEFAULT_USE_CONDITIONS_ICONS
from solrorm import (
    SolrAutomaticQuery,
    SolrBooleanField,
    SolrDateTimeField,
    SolrEntity,
    SolrField,
    SolrFloatField,
    SolrIntField,
    SolrJsonField,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class UseCondition:
    use_condition_note: str
    use_class: str
    use_class_label: str
    use_condition_rule: str
    use_class_note: str

    @classmethod
    def from_dict(cls, source_dict):
        return cls(
            use_condition_note=source_dict.get("use_condition_note"),
            use_class=source_dict.get("use_class"),
            use_class_label=source_dict.get("use_class_label"),
            use_condition_rule=source_dict.get("use_condition_rule"),
            use_class_note=source_dict.get("use_class_note"),
        )


class Dataset(SolrEntity, EntityWithSlugs):
    """
    Subclass of SolrEntity that is used as default entity
    """

    # specifies the list of compatibles connectors
    COMPATIBLE_CONNECTORS = ["Limesurvey", "Geo", "Json", "Dats", "Daisy"]

    id = SolrField("id")
    # indexed so that a search on a former id finds the entity
    former_ids = SolrField("former_ids", multivalued=True)
    title = SolrField("title")
    description = SolrField("description")
    data_standards = SolrField("data_standards", multivalued=True)
    data_types = SolrField("data_types", multivalued=True)
    dataset_created = SolrDateTimeField("dataset_created")
    dataset_modified = SolrDateTimeField("dataset_modified")
    file_formats = SolrField("file_formats", multivalued=True)
    version = SolrField("version", indexed=False)
    studies_metadata = SolrField("studies_metadata", multivalued=True)
    projects_metadata = SolrField("projects_metadata", multivalued=True)
    dataset_link_href = SolrField("dataset_link_href")
    dataset_link_label = SolrField("dataset_link_label")
    fair_assessment_link_pre = SolrField("fair_assessment_link_pre")
    fair_assessment_link_post = SolrField("fair_assessment_link_post")
    fair_score_representation_pre = SolrFloatField("fair_score_representation_pre")
    fair_score_representation_post = SolrFloatField("fair_score_representation_post")
    fair_score_content_pre = SolrFloatField("fair_score_content_pre")
    fair_score_content_post = SolrFloatField("fair_score_content_post")
    fair_score_hosting_pre = SolrFloatField("fair_score_hosting_pre")
    fair_score_hosting_post = SolrFloatField("fair_score_hosting_post")
    fair_score_overall_pre = SolrFloatField("fair_score_overall_pre")
    fair_score_overall_post = SolrFloatField("fair_score_overall_post")
    fair_indicators_href_pre = SolrField("fair_indicators_href_pre")
    fair_indicators_href_post = SolrField("fair_indicators_href_post")
    fair_indicators_pre = SolrField("fair_indicators_pre")
    fair_indicators_post = SolrField("fair_indicators_post")
    fair_evaluation = SolrField("fair_evaluation")
    e2e = SolrBooleanField("e2e")
    hosted = SolrBooleanField("hosted")
    use_conditions = SolrJsonField("use_conditions")
    storages = SolrJsonField("storages")
    use_conditions_class_label = SolrField(
        "use_conditions_class_label", multivalued=True
    )
    access_mode = SolrField("access_mode")
    platform = SolrField("platform")
    query_class = SolrAutomaticQuery
    samples_number = SolrField("samples_number", indexed=False)
    treatment_category = SolrField("treatment_category", multivalued=True)
    treatment_name = SolrField("treatment_name", multivalued=True)
    disease = SolrField("disease", multivalued=True)
    samples_type = SolrField("samples_type", multivalued=True)
    # every contact person as {"name", "affiliation", "email"}
    dataset_contacts = SolrJsonField("dataset_contacts")
    form_id = SolrIntField("form_id")
    request_pdf_enabled = SolrBooleanField("request_pdf_enabled")
    deprecated = SolrField("deprecated")
    deprecation_date = SolrDateTimeField("deprecation_date")
    deprecation_notes = SolrField("deprecation_notes")
    released_on = SolrDateTimeField("released_on")
    size = SolrField("size")
    checksum = SolrField("checksum")
    checksum_algorithm = SolrField("checksum_algorithm")
    number_of_files = SolrIntField("number_of_files")

    def __init__(
        self,
        title: str = None,
        entity_id: str = None,
        e2e: bool = False,
        hosted: bool = False,
        deprecated: str = "Active",
    ) -> None:
        """
        Initialize a new Dataset instance with title and entity_id
        @param title: title of the Dataset
        @param entity_id:  id of the Dataset
        """
        super().__init__(entity_id)
        self.title = title
        self.e2e = e2e
        self.hosted = hosted
        self.deprecated = deprecated

    def set_computed_values(self):
        results = dict()  # using dict instead of set to preserve order
        for condition in self.use_conditions or []:
            use_condition = UseCondition.from_dict(condition)
            results[use_condition] = None
        self.use_conditions_class_label = [u.use_class_label for u in results]
        self.use_conditions = [r.__dict__ for r in results.keys()]
        self.access_mode = "Open" if self.dataset_link_href else "Controlled"

    @property
    def use_conditions_by_type(self):
        results = defaultdict(list)
        mapping_icons = app.config.get(
            "USE_CONDITIONS_ICONS", DEFAULT_USE_CONDITIONS_ICONS
        )
        icons = {}
        for use_condition in self.use_conditions:
            if use_condition.get("use_condition_rule"):
                results[use_condition.get("use_condition_rule")].append(use_condition)
        for condition_type in results:
            icons[condition_type] = mapping_icons.get(condition_type)
        return results, icons

    @property
    def contact_persons(self):
        """
        The contact persons of the dataset, each a dict with name, affiliation
        and email.
        """
        return self.dataset_contacts or []

    def access_request_contact(self):
        """
        The single contact the access request PDF and the study author need: the
        name of the last contact person, the affiliation and the email of the last
        contact persons that have one.

        @return: dict with the keys name, affiliation and email, None when unknown
        """
        contacts = self.contact_persons
        return {
            "name": contacts[-1]["name"] if contacts else None,
            "affiliation": next(
                (c["affiliation"] for c in reversed(contacts) if c.get("affiliation")),
                None,
            ),
            "email": next(
                (c["email"] for c in reversed(contacts) if c.get("email")),
                None,
            ),
        }

    def get_keywords(self):
        keywords = [
            self.data_standards,
            self.file_formats,
            self.data_types,
            self.disease,
            self.treatment_category,
            self.treatment_name,
        ]
        if self.study_entity:
            keywords.append(self.study_entity.samples_type)
        return keywords

    def to_json_ld(self) -> dict:
        """
        schema.org Dataset following the Bioschemas Dataset profile
        (https://bioschemas.org/profiles/Dataset), serialised in the dataset page.
        Only the properties the dataset has values for are included.
        @return: JSON-LD as a dict
        """
        url = json_ld.entity_url("dataset", self.id)
        study = self.study_entity
        project = study.project_entity if study else self.project_entity
        creators = [
            json_ld.without_empty_values(
                {
                    "@type": "Person",
                    "name": contact.get("name"),
                    "affiliation": {
                        "@type": "Organization",
                        "name": contact["affiliation"],
                    }
                    if contact.get("affiliation")
                    else None,
                    "email": contact.get("email"),
                }
            )
            for contact in self.contact_persons
            if contact.get("name")
        ]
        distribution = None
        if self.dataset_link_href:
            distribution = json_ld.without_empty_values(
                {
                    "@type": "DataDownload",
                    "url": self.dataset_link_href,
                    "name": self.dataset_link_label,
                }
            )
        is_part_of = [
            json_ld.entity_url(entity_name, entity.id)
            for entity_name, entity in (("study", study), ("project", project))
            if entity
        ]
        return json_ld.without_empty_values(
            {
                "@context": json_ld.SCHEMA_CONTEXT,
                "@type": "Dataset",
                "@id": url,
                json_ld.CONFORMS_TO: json_ld.conforms_to(
                    "https://bioschemas.org/profiles/Dataset/1.0-RELEASE"
                ),
                "name": self.title,
                "description": self.description
                or self._default_json_ld_description(study, project),
                "identifier": json_ld.identifier(self.id, self.former_ids),
                "url": url,
                "keywords": json_ld.flatten_keywords(self.get_keywords()),
                "license": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
                "includedInDataCatalog": json_ld.data_catalog(),
                "creator": creators,
                "measurementTechnique": self.data_types,
                "version": self.version,
                "dateCreated": json_ld.iso_date(self.dataset_created),
                "dateModified": json_ld.iso_date(self.dataset_modified),
                "datePublished": json_ld.iso_date(self.released_on),
                "conditionsOfAccess": ", ".join(self.use_conditions_class_label or []),
                "distribution": distribution,
                "isPartOf": is_part_of,
            }
        )

    def _default_json_ld_description(self, study, project) -> str:
        """
        Factual description used when the dataset has none, as the Bioschemas profile
        requires one.
        """
        description = f"Dataset {self.title}"
        if study and study.title:
            description += f" from the study {study.title}"
        if project and project.title:
            description += f" of the project {project.title}"
        catalog_title = app.config.get("TITLE", "Data Catalogue")
        return f"{description}, described in the {catalog_title}."


@dataclass
class StudyDataset:
    dataset: InitVar[SolrEntity] = None
    study: InitVar[SolrEntity] = None
    title: str = field(init=False)
    dataset_id: str = field(init=False)
    create_date: str = field(init=False)
    study_title: str = field(init=False)
    study_id: str = field(init=False)
    hosted: bool = field(init=False)
    access_mode: bool = field(init=False)
    is_deprecated: bool = field(init=False)

    def __post_init__(self, dataset: SolrEntity, study: SolrEntity):
        self.title = dataset.title
        self.dataset_id = dataset.id
        self.create_date = (
            str(dataset.dataset_created.date()) if dataset.dataset_created else "-"
        )
        self.study_title = study.title if study else "-"
        self.study_id = study.id if study else "-"
        self.hosted = "Yes" if dataset.hosted else "No"
        self.is_deprecated = (
            dataset.deprecated != "Active" if dataset.deprecated else False
        )
