# DCAT-AP-LU SHACL shapes

`dcat_ap_lu_CM_shapes.ttl` is a copy of
`implementation/dcat_ap_lu/shacl_shapes/dcat_ap_lu_CM_shapes.ttl` from the DCAT-AP-LU
repository (https://gitlab.com/mindig_lu/DCAT-AP-LU), version 2.1.1, commit
`5cf538b34a2ae8dab4f3458f06ea39aee4a96137`. It is licensed under CC-BY 4.0 by its
authors (Ministry for Digitalisation of Luxembourg, Luxembourg National Data Service).

The tests and the `flask export validate dcat-ap-lu` command validate the DCAT-AP-LU
export against it with pySHACL, without inference, as the profile's own
`scripts/validation_runner.py` does. Updating the file to a new version
of the profile is a deliberate change.

The file is never edited. Two defects of this version are corrected in memory by
`datacatalog/exporter/dcat_ap_lu_validation.py`, and a test checks they are still there,
so a fixed upstream version shows up:

- `sh:datatype rdfs:Resource` on `dcat:accessURL`, `dcat:downloadURL`,
  `dcat:endpointURL`, `dcat:endpointDescription`, `dct:relation` and
  `dct:isReferencedBy` can only be satisfied by a literal, whereas DCAT requires an IRI.
  It is replaced by `sh:nodeKind sh:IRI`.
- `sh:class skos:Concept` on `dcat:themeTaxonomy`, where DCAT-AP says
  `skos:ConceptScheme`. It is replaced by `skos:ConceptScheme`.
