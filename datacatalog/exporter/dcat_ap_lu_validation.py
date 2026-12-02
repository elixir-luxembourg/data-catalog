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
 datacatalog.exporter.dcat_ap_lu_validation
 -------------------

Validation of graphs against the SHACL shapes of DCAT-AP-LU, copied in
datacatalog/exporter/shapes (see the README there for the corrections made in memory).
"""

import functools
import os
from dataclasses import dataclass, field
from typing import Iterable, List, Optional

import pyshacl
from rdflib import Graph, Namespace, URIRef
from rdflib.namespace import RDF, RDFS, SH, SKOS

SHAPES_PATH = os.path.join(
    os.path.dirname(os.path.realpath(__file__)),
    "shapes",
    "dcat_ap_lu_CM_shapes.ttl",
)
SHAPES = Namespace("https://mindig_lu.gitlab.io/DCAT-AP-LU#")

# property shapes declaring an IRI property with sh:datatype rdfs:Resource
IRI_PROPERTY_SHAPES = [
    SHAPES["dcat-Distribution-dcat-accessURL"],
    SHAPES["dcat-Distribution-dcat-downloadURL"],
    SHAPES["dcat-DataService-dcat-endpointURL"],
    SHAPES["dcat-DataService-dcat-endpointDescription"],
    SHAPES["dcat-Dataset-dct-relation"],
    SHAPES["dcat-Dataset-dct-isReferencedBy"],
]
THEME_TAXONOMY_SHAPE = SHAPES["dcat-Catalog-dcat-themeTaxonomy"]


def load_original_shapes() -> Graph:
    return Graph().parse(SHAPES_PATH, format="turtle")


@functools.lru_cache(maxsize=1)
def load_corrected_shapes() -> Graph:
    shapes = load_original_shapes()
    for shape in IRI_PROPERTY_SHAPES:
        shapes.remove((shape, SH.datatype, RDFS.Resource))
        shapes.add((shape, SH.nodeKind, SH.IRI))
    shapes.remove((THEME_TAXONOMY_SHAPE, SH["class"], SKOS.Concept))
    shapes.add((THEME_TAXONOMY_SHAPE, SH["class"], SKOS.ConceptScheme))
    return shapes


@dataclass(frozen=True)
class Violation:
    severity: str
    focus_node: str
    path: Optional[str]
    message: str

    def __str__(self) -> str:
        path = f" {self.path}" if self.path else ""
        return f"{self.severity}: {self.focus_node}{path}: {self.message}"


@dataclass
class ValidationReport:
    conforms: bool
    violations: List[Violation] = field(default_factory=list)
    text: str = ""


def validate(graph: Graph) -> ValidationReport:
    """
    Validate a graph against the corrected DCAT-AP-LU shapes, without inference,
    as the profile's own validation runner does.
    """
    conforms, results_graph, text = pyshacl.validate(
        graph, shacl_graph=load_corrected_shapes(), inference="none"
    )
    return ValidationReport(
        conforms=conforms, violations=violations_of(results_graph), text=text
    )


def violations_of(results_graph: Graph) -> List[Violation]:
    violations = []
    for result in results_graph.subjects(RDF.type, SH.ValidationResult):
        severity = results_graph.value(result, SH.resultSeverity)
        path = results_graph.value(result, SH.resultPath)
        messages: Iterable = results_graph.objects(result, SH.resultMessage)
        violations.append(
            Violation(
                severity=local_name(severity) if severity else "Violation",
                focus_node=str(results_graph.value(result, SH.focusNode)),
                path=str(path) if path is not None else None,
                message="; ".join(str(message) for message in messages),
            )
        )
    return sorted(violations, key=lambda v: (v.focus_node, v.path or "", v.message))


def local_name(iri: URIRef) -> str:
    return str(iri).rsplit("#", 1)[-1]


@dataclass
class DatasetValidation:
    dataset_id: str
    title: str
    violations: List[Violation] = field(default_factory=list)
    # why the record could not be built, when it could not
    error: Optional[str] = None

    @property
    def conforms(self) -> bool:
        return self.error is None and not self.violations


def validate_datasets(datasets: Iterable, exporter) -> List[DatasetValidation]:
    """
    Build the record of each dataset the exporter accepts and validate it.
    Datasets the exporter does not accept (not open access) are left out.
    @param exporter: a DCATAPExporter, whose settings the records are built from
    """
    validations = []
    for dataset in datasets:
        if not exporter.accepts(dataset):
            continue
        validation = DatasetValidation(dataset_id=dataset.id, title=dataset.title)
        try:
            graph = exporter.build_graph(dataset)
        except Exception as exception:
            validation.error = f"{type(exception).__name__}: {exception}"
        else:
            report = validate(graph)
            validation.violations = report.violations
            if not report.conforms and not report.violations:
                validation.error = report.text
        validations.append(validation)
    return validations


def report_lines(validations: List[DatasetValidation], profile_name: str) -> List[str]:
    """
    A plain text report: one line for the totals, then each record that does not
    conform with its violations.
    """
    failures = [v for v in validations if not v.conforms]
    lines = [
        f"{profile_name} validation of {len(validations)} open access datasets: "
        f"{len(validations) - len(failures)} conform, {len(failures)} do not."
    ]
    for validation in failures:
        lines.append("")
        lines.append(f"{validation.title} ({validation.dataset_id})")
        if validation.error:
            lines.append(f"  could not be validated: {validation.error}")
        for violation in validation.violations:
            lines.append(f"  - {violation}")
    return lines
