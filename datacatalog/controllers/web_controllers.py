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
datacatalog.web_controllers
-------------------

HTML endpoints:
    - entities_search
    - search
    - entity_details
    - about
    - dcat_catalog
    - request_access
"""

import logging
import re
from typing import List, Optional, Tuple

from flask import (
    Request,
    Response,
    abort,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user, login_required
from flask_wtf.csrf import CSRFError
from slugify import slugify
from solrorm import (
    Facet,
    SolrEntity,
    SolrQuery,
    SolrQueryException,
    escape_solr_value,
)
from solrorm.orm import fuzzy_search_suffix
from werkzeug.wrappers import response

from datacatalog.models.dataset import StudyDataset

from .. import app, get_access_handler, login_manager
from ..acces_handler.access_handler import ApplicationState
from ..acces_handler.rems_handler import RemsAccessHandler
from ..authentication.identity_claims import extract_identity_claims
from ..exceptions import (
    AuthenticationException,
    CouldNotCloseApplicationException,
    DataCatalogException,
)
from ..exporter.dcat_ap_lu_catalog import (
    CATALOG_EXPORTERS,
    CATALOG_MODELS,
    catalog_model,
    read_catalog_content,
)
from ..exporter.dcat_ap_lu_exporter import RDFLIB_FORMATS
from ..exporter.export_models import (
    EXPORT_MODELS,
    RDF_FORMATS,
    ExportModel,
    export_models_for,
)
from ..pagination import Pagination

logger = logging.getLogger(__name__)

RESULTS_PER_PAGE = 5
FAIR_VALUES = app.config.get("FAIR_VALUES")
FAIR_VALUES_SHOW = app.config.get("FAIR_VALUES_SHOW")
FAIR_EVALUATIONS_SHOW = app.config.get("FAIR_EVALUATIONS_SHOW")


def make_key():
    return request.full_path


HTML_MIMETYPE = "text/html"
# the types an entity page with a DCAT record can be asked for, HTML first so
# that it wins ties such as */*
RDF_PAGE_MIMETYPES = [HTML_MIMETYPE] + [f.mimetype for f in RDF_FORMATS]


def has_dcat_record(entity_name: str) -> bool:
    """
    Whether pages of this entity type can answer with a DCAT record: a DCAT
    model of the export registry describes the type, whether or not the
    instance enables it
    """
    return any(
        entity_name in EXPORT_MODELS[name].entity_names
        for name in CATALOG_MODELS
        if name in EXPORT_MODELS
    )


def negotiated_mimetype(entity_name: str) -> str:
    """
    The type of the entity page the Accept header prefers: the page of an
    entity type with a DCAT record also answers in RDF, others are always HTML
    """
    if not has_dcat_record(entity_name):
        return HTML_MIMETYPE
    return request.accept_mimetypes.best_match(
        RDF_PAGE_MIMETYPES, default=HTML_MIMETYPE
    )


def entity_details_cache_key(entity_name: str, entity_id: str) -> str:
    """
    Cache key of an entity page: its path, plus the negotiated type when it is
    not HTML, so that HTML and RDF clients never get each other's response
    """
    key = f"view/{request.path}"
    mimetype = negotiated_mimetype(entity_name)
    return key if mimetype == HTML_MIMETYPE else f"{key}#{mimetype}"


def dcat_model_for(entity_name: str, entity: SolrEntity) -> Optional[ExportModel]:
    """
    The DCAT profile the entity page answers with when RDF is asked for:
    DCAT-AP-LU, else DCAT-AP, None when neither is offered for this entity
    """
    models = {
        model.name: model for model in export_models_for(app, entity_name, entity)
    }
    return next((models[name] for name in CATALOG_MODELS if name in models), None)


def dcat_record_response(
    entity_name: str, entity: SolrEntity, model: Optional[ExportModel], mimetype: str
) -> Response:
    """
    The DCAT record of an entity, inline, in the RDF type negotiated; 406 with
    the page's address when the entity has no DCAT record here
    """
    if model is None:
        page_url = url_for(
            "entity_details",
            entity_name=entity_name,
            entity_id=entity.id,
            _external=True,
        )
        response = make_response(
            f"This {entity_name} has no {mimetype} description here. "
            f"Its page is {page_url}\n",
            406,
        )
        response.mimetype = "text/plain"
    else:
        serialization_format = next(f for f in model.formats if f.mimetype == mimetype)
        response = make_response(model.render(entity, serialization_format.name))
        response.mimetype = mimetype
    response.vary.add("Accept")
    return response


# errors handlers


@app.errorhandler(CSRFError)
def csrf_error(reason) -> Response:
    logger.warning("CSRF error")
    explanation = "The session might have timed out, try to go back and refresh the page before doing any action"
    return (
        render_template(
            "error.html", message="Error 400 - " + str(reason), explanation=explanation
        ),
        400,
    )


@app.errorhandler(AuthenticationException)
def authentication_errors(reason) -> Response:
    logger.warning("Authentication error %s", reason)
    return (
        render_template(
            "error.html",
            message=f"Authentication Error - {reason.status}",
            explanation=reason,
        ),
        reason.status,
    )


@app.errorhandler(404)
def page_not_found(e) -> Response:
    """
    Customize the 404 pages
    @param e: the exception that triggered the 404
    @type e: Exception
    @return: a custom 404 page
    @rtype:  str
    """
    logger.debug("Page not found", exc_info=e)
    return (
        render_template(
            "error.html", message="Error 404 - Page not found", show_home_link=True
        ),
        404,
    )


@app.errorhandler(500)
def internal_server_error(e) -> Response:
    """
    Customize the 500 pages
    @param e: the exception that triggered the 500
    @type e: Exception
    @return: a custom 500 page
    @rtype:  str
    """
    logger.error("Internal server error", exc_info=e)
    return (
        render_template(
            "error.html",
            message="Error 500 - Internal server error",
            show_home_link=True,
        ),
        500,
    )


@app.route("/<entity_name>s", methods=["GET"])
@app.cache.cached(query_string=True)
def entities_search(entity_name: str) -> Response:
    """
    Generic search endpoint for any entity
    @param entity_name:  the name of the entity we want to browse/search
    @return: html page showing the search results and facets
    """
    try:
        entity_class = app.config["entities"][entity_name]
    except KeyError:
        logger.error("unkown entity name %s", entity_name)
        abort(404)
    logger.debug("entities search for entity name %s", entity_name)
    search_examples = app.config.get("SEARCH_EXAMPLES", {}).get(entity_name)
    exporter = getattr(app, "excel_exporter", None)
    return default_search(
        request,
        exporter=exporter,
        entity=entity_class,
        template="search_" + entity_name + ".html",
        search_examples=search_examples,
    )


@app.route("/", methods=["GET"])
@app.cache.cached(query_string=True)
def home() -> Response:
    """
    Search view for default entity, home page
    @return: html page showing the search results and facets for default entity
    """
    no_landing = app.config.get("NO_LANDING", False)
    if no_landing:
        exporter = getattr(app, "excel_exporter", None)
        default_entity = app.config["entities"][
            app.config.get("DEFAULT_ENTITY", "dataset")
        ]
        return default_search(request, exporter=exporter, entity=default_entity)
    else:
        return landing()


def landing():
    entities = app.config["entities"]
    counts_entities = {}
    for entity_name, entity_class in entities.items():
        counts_entities[entity_name] = entity_class.query.count()
    return render_template("landing.html", counts_entities=counts_entities)


@app.route("/search", methods=["GET"])
@app.cache.cached(query_string=True)
def search() -> Response:
    """
    Search view for default entity, home page
    @return: html page showing the search results and facets for default entity
    """
    exporter = getattr(app, "excel_exporter", None)
    default_entity = app.config["entities"][app.config.get("DEFAULT_ENTITY", "dataset")]
    return default_search(request, exporter=exporter, entity=default_entity)


# constant score given to the entity whose id (or former id) is the query, far
# above any text relevance score so that it always comes first
EXACT_ID_MATCH_SCORE = 1000000


def build_query_with_exact_id_match(searcher: SolrQuery, query: str) -> str:
    """
    Build the fuzzy text query solrorm builds for a search, plus the entity
    whose id or former id is the query, listed first.
    The text part is the query solrorm's C{search(query, fuzzy=True)} sends, so
    the other results and their scores are unchanged: the id clauses match at
    most one more entity and score nothing on the others.
    @param searcher: the query object of the searched entity
    @param query: the user query, not empty
    @return: the solr query, to pass to C{search} with C{edismax=True}
    """
    entity_name = escape_solr_value(searcher.entity_name)
    fuzzy_suffix = fuzzy_search_suffix(searcher.solr_orm.settings)
    text_query = (
        f"({entity_name}_text_:'{query}' "
        f"OR {entity_name}_textfuzzy_:{query}{fuzzy_suffix})"
    )
    if getattr(searcher.class_object, "ADD_PREFIX_ID", True):
        solr_id = f"{searcher.entity_name}_{query}"
    else:
        solr_id = query
    return (
        f"({text_query}"
        f' OR id:"{escape_solr_value(solr_id)}"^={EXACT_ID_MATCH_SCORE}'
        f' OR {entity_name}_former_ids:"{escape_solr_value(query)}"'
        f"^={EXACT_ID_MATCH_SCORE})"
    )


def default_search(
    search_request: Request,
    extra_filter: List[str] = None,
    template: str = None,
    facets_order: List[str] = None,
    results_per_page: int = None,
    exporter: object = None,
    entity: SolrEntity = None,
    search_examples: List[str] = None,
) -> Response:
    """
    Compute search results and render the search template
    @param search_request: the flask request object
    @param extra_filter: can be used to apply extra filters on the search, example ['status': 'completed']
    @param template: allows overriding the template used: default is search_`entity_name`.html
    @param facets_order: to override the default facets
    @param results_per_page: number of results per page
    @param exporter: to allow custom exporter (e.g. excel exporter)
    @param entity: the entity class
    :param search_examples: will be showed as queries examples below the search field
    @return: HTML page showing search results
    """
    query = search_request.args.get("query", "").strip()
    searcher: SolrQuery = entity.query
    entity_type = searcher.entity_name
    logger.debug("searching entity %s with query %s", entity_type, query)
    if template is None:
        template = "search_" + entity_type + ".html"
    searcher_default_sort, searcher_default_sort_order = searcher.get_default_sort(
        query
    )
    page = search_request.args.get("page", "1").strip()
    sort_by = search_request.args.get("sort_by", searcher_default_sort)
    sort_order = search_request.args.get("order", searcher_default_sort_order)

    export_excel = "export_excel" in search_request.args and exporter

    results_per_page = results_per_page or app.config.get("RESULTS_PER_PAGE", 20)
    sort_options, sort_labels = searcher.get_sort_options()
    try:
        page = int(page)
    except ValueError:
        page = 1
    if (
        page < 1
        or sort_order not in ["asc", "desc", None]
        or (sort_by and isinstance(sort_by, str) and sort_by not in sort_options)
    ):
        return render_template("error.html", message="wrong parameters"), 400
    if export_excel:
        rows = 100000
        start = 0
    else:
        rows = results_per_page
        start = (page - 1) * results_per_page
    facets_order = facets_order or app.config.get("FACETS_ORDER", {}).get(
        entity_type, []
    )
    # only do facet when some records are present as solr triggers an error if not
    if searcher.count() > 0:
        facets = searcher.get_facets(facets_order)
        no_default = search_request.args.getlist("no_default", None)
        if no_default is None:
            no_default = []
        for facet in facets.values():
            if facet.field_name in search_request.args:
                values = search_request.args.getlist(facet.field_name)
                facet.set_values(values)
            else:
                if facet.field_name not in no_default:
                    facet.use_default()
    else:
        facets = {}

    cursor_enabled = app.config.get("USE_CURSOR_PAGINATION", False)
    cursor, prev_cursor = None, None
    if cursor_enabled and not export_excel:
        cursor = search_request.args.get("cursor", "*")
        prev_cursor = search_request.args.get("prev_cursor")

    try:
        fq = None
        if extra_filter:
            fq = [extra_filter]
        if entity_type:
            entity_filter = "type:" + entity_type
            if not fq:
                fq = []
            fq.append(entity_filter)

        # a query naming a solr field (e.g. dataset_title:x) becomes a filter
        # in solrorm and is left as it is
        if (
            query
            and query != "*:*"
            and not (":" in query and searcher.query_has_solr_query_field(query))
        ):
            # sent as it is (edismax), the fuzzy text part being built here
            solr_query = build_query_with_exact_id_match(searcher, query)
            fuzzy, edismax = False, True
        else:
            solr_query = query
            fuzzy, edismax = True, False
        results = searcher.search(
            solr_query,
            rows=rows,
            start=start,
            sort=sort_by,
            sort_order=sort_order,
            facets=facets.values(),
            fuzzy=fuzzy,
            edismax=edismax,
            fq=fq,
            cursor=cursor,
        )
    except (NotImplementedError, SolrQueryException) as e:
        logger.error(str(e), exc_info=e)
        return render_template(
            "error.html",
            message="a problem occurred while querying the indexer",
            explanation="see log for more details",
        )

    if export_excel:
        if not current_user.is_authenticated:
            return login_manager.unauthorized()
        excel_exporter = exporter()
        return excel_exporter.export_results_as_xlsx(
            entity_type, getattr(results, entity_type + "s")
        )
    total_count = results.hits if results else 0
    pagination = Pagination(page, results_per_page, total_count)
    ordered_facets = []
    # a FACETS_ORDER entry may carry default values as a third element
    for attribute_name, *_ in facets_order:
        facet = facets.get(attribute_name, None)
        if facet is not None:
            ordered_facets.append(facet)

    return render_template(
        template,
        results=results,
        pagination=pagination,
        sort_options=sort_options,
        sort_labels=sort_labels,
        selected_sort=sort_by,
        sort_order=sort_order,
        cursor_enabled=cursor_enabled,
        current_cursor=cursor if cursor_enabled else None,
        prev_cursor=prev_cursor,
        facets=ordered_facets,
        fair_values=FAIR_VALUES,
        fair_values_show=FAIR_VALUES_SHOW,
        fair_evaluations_show=FAIR_EVALUATIONS_SHOW,
        search_examples=search_examples,
    )


@app.route("/e/<entity_name>/<entity_id>", methods=["GET"])
@app.cache.cached(make_cache_key=entity_details_cache_key)
def entity_details(entity_name: str, entity_id: str) -> Response:
    """
    Show the detailed view of a specific entity
    Template used is `entity_name`.html
    A dataset page answers with the dataset's DCAT record instead when the
    Accept header prefers Turtle, JSON-LD or RDF/XML to HTML.
    @param entity_name: name of the entity class
    @param entity_id: id of the entity
    @return: HTML page, or the DCAT record of a dataset
    """
    try:
        values = get_entity_with_facets(entity_name, entity_id)
    except SolrQueryException as e:
        logger.error(str(e), exc_info=e)
        return render_template(
            "error.html",
            message="a problem occurred while querying the indexer",
            explanation="see log for more details",
        )
    if isinstance(values, response.Response):
        return values
    results, facets = values
    entity = results.entities[0]
    dcat_model = dcat_model_for(entity_name, entity)
    mimetype = negotiated_mimetype(entity_name)
    if mimetype != HTML_MIMETYPE:
        return dcat_record_response(entity_name, entity, dcat_model, mimetype)
    entity_class = entity.__class__
    searcher = entity.query
    searcher_default_sort, searcher_default_sort_order = searcher.get_default_sort("")
    available_field_names = [x.field_name for x in facets]
    solr_fields = app.config["_solr_orm"].get_fields_for_class(entity_class)
    facets_base_url = {
        key: (
            url_for(
                "entities_search",
                entity_name=entity_name,
                query="",
                sort_by=searcher_default_sort,
                order=searcher_default_sort_order,
            )
            + f"&{key}="
            if key in available_field_names
            else None
        )
        for key in solr_fields.keys()
    }

    kwargs = {
        entity_name: entity,
        "facets": facets,
        "facets_url": facets_base_url,
        "results": results,
        "has_access": False,
        "attachments_exist": False,
        "show_deprecated": request.args.get("show_deprecated", "false") == "true",
        "export_models": export_models_for(app, entity_name, entity),
        "dcat_model": dcat_model,
    }

    if hasattr(entity, "contacts"):
        kwargs["contacts"] = [contact.to_json() for contact in entity.contacts or []]

    if app.config.get("PUBLIC_FILE_STORAGE_ROOT"):
        kwargs["attachment_url"] = url_for(
            "api_entity_attachments", entity_name=entity_name, entity_id=entity_id
        )
        kwargs["attachments_exist"] = entity.attachment_exists()

    if current_user.is_authenticated:
        logger.info(
            "User %s visiting entity page %s: %s",
            current_user.id,
            entity_name,
            entity_id,
        )
        handler = get_access_handler(current_user, entity_name)
        if handler and handler.supports_listing_accesses():
            access = handler.has_access(entity)
            logger.info(
                "User %s %s access to %s %s",
                current_user.id,
                "has" if access else "doesn't have",
                entity_id,
                entity_name,
            )
            kwargs["has_access"] = access

    if entity.studies_entities or entity.datasets_entities:
        kwargs["study_datasets"] = _get_entity_datasets(entity)
        kwargs["has_deprecated_datasets"] = any(
            study_dataset.is_deprecated for study_dataset in kwargs["study_datasets"]
        )
        if not kwargs["show_deprecated"]:
            kwargs["study_datasets"] = [
                study_dataset
                for study_dataset in kwargs["study_datasets"]
                if not study_dataset.is_deprecated
            ]

    page = make_response(
        render_template(
            entity_name + ".html", fair_evaluations_show=FAIR_EVALUATIONS_SHOW, **kwargs
        )
    )
    if has_dcat_record(entity_name):
        page.vary.add("Accept")
    return page


def _get_entity_datasets(entity: SolrEntity) -> List[StudyDataset]:
    study_datasets = []
    datasets_ids = set()
    for study in entity.studies_entities:
        for dataset in study.datasets_entities:
            study_datasets.append(StudyDataset(dataset, study))
            datasets_ids.add(dataset.id)

    # some datasets have no studies
    for dataset in entity.datasets_entities:
        if dataset.id in datasets_ids:
            continue
        study_datasets.append(StudyDataset(dataset, None))
    # Sort datasets: non-deprecated first (alphabetically), then deprecated (alphabetically)
    study_datasets.sort(
        key=lambda sd: (
            sd.is_deprecated,
            getattr(getattr(sd, "dataset", None), "title", "").lower(),
        )
    )
    return study_datasets


@app.route("/r/<entity_name>/<slug_name>", methods=["GET"])
@app.cache.cached()
def entity_by_slug(entity_name: str, slug_name: str) -> Response:
    try:
        entity_class = app.config["entities"][entity_name]
    except KeyError:
        abort(404)
    entity = entity_class.query.get_by_slug(slugify(slug_name))
    if entity is None:
        abort(404)
    return redirect(
        url_for("entity_details", entity_name=entity_name, entity_id=entity.id),
        code=301,
    )


def get_entity(entity_name: str, entity_id: str) -> SolrEntity:
    """
    Retrieve an entity from Solr and create an instance of the corresponding Entity
    @param entity_name: name of the entity class
    @param entity_id: id of the entity
    @return: an instance of the corresponding entity or 404 if not found
    """
    try:
        entity_class = app.config["entities"][entity_name]
    except KeyError:
        abort(404)
    entity = entity_class.query.get(entity_id)
    if entity is None:
        abort(404)
    return entity


def get_entity_with_facets(
    entity_name: str, entity_id: str
) -> Tuple[SolrEntity, List[Facet]]:
    facets_order = app.config.get("FACETS_ORDER", {}).get(entity_name, [])
    try:
        entity_class = app.config["entities"][entity_name]
    except KeyError:
        abort(404)
    searcher = entity_class.query
    # only do facet when some records are present as solr triggers an error if not
    facets = searcher.get_facets(facets_order)
    # for facet in facets.values():
    #     facet.use_default()
    if entity_class.ADD_PREFIX_ID:
        fq_id = "id:{}_{} or {}_former_ids:{}".format(
            entity_name, entity_id, entity_name, entity_id
        )
    else:
        fq_id = "id:{} or {}_former_ids:{}".format(entity_id, entity_name, entity_id)
    fq = [fq_id]
    results = searcher.search(query="", fq=fq, rows=1, facets=facets.values())
    ordered_facets = []
    if results is None or not results.entities:
        abort(404)
    entity = results.entities[0]
    # check if URL doesn't match current id (using a former id)
    if entity.id != entity_id:
        # in this case, redirect to current id
        return redirect(
            url_for("entity_details", entity_name=entity_name, entity_id=entity.id)
        )
    # a FACETS_ORDER entry may carry default values as a third element
    for attribute_name, *_ in facets_order:
        facet = facets.get(attribute_name, None)
        if facet is not None:
            values = getattr(entity, attribute_name)
            if values:
                facet.set_values(values)
            ordered_facets.append(facet)
    return results, ordered_facets


@app.route("/about", methods=["GET"])
@app.cache.cached()
def about() -> Response:
    """
    Static about page
    @return: HTML page
    """
    return render_template("about.html")


@app.route("/help", methods=["GET"])
@app.cache.cached()
def help() -> Response:
    """
    Static help page
    @return: HTML page
    """
    return render_template("help.html")


@app.route("/e/<entity_name>/<entity_id>/export", methods=["GET"])
@app.cache.cached(query_string=True)
def export_entity(entity_name: str, entity_id: str) -> Response:
    """
    Download the metadata of an entity in one of the export models
    (query parameter model, DATS by default) and one of its serialization
    formats (query parameter format, the model's default one if not given)
    @param entity_name: name of the entity class
    @param entity_id: id of the entity
    @return: the metadata file, 400 for a model or a format that cannot be used
    """
    entity = get_entity(entity_name, entity_id)
    model_name = request.args.get("model", "dats")
    available_models = {
        model.name: model for model in export_models_for(app, entity_name, entity)
    }
    model = available_models.get(model_name)
    if model is None:
        abort(400, description=f"Export model {model_name} is not available here")
    format_name = request.args.get("format")
    serialization_format = (
        model.get_format(format_name) if format_name else model.default_format
    )
    if serialization_format is None:
        abort(
            400, description=f"Format {format_name} is not available for {model.label}"
        )
    try:
        content = model.render(entity, serialization_format.name)
    except Exception as e:
        logger.error(
            "error during %s export of entity %s (%s)",
            model.name,
            entity_id,
            entity_name,
            exc_info=e,
        )
        flash(
            f"The export of metadata as {model.label} is currently not available. "
            "Please try again later.",
            category="error",
        )
        return redirect(
            url_for("entity_details", entity_name=entity_name, entity_id=entity_id)
        )
    filename = (
        re.sub("[^A-Za-z0-9_.-]+", "_", entity.id)
        + f".{model.name}.{serialization_format.extension}"
    )
    response = make_response(content)
    response.mimetype = serialization_format.mimetype
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return response


@app.route("/e/<entity_name>/<entity_id>/export_dats_entity", methods=["GET"])
def export_dats_entity(entity_name: str, entity_id: str) -> Response:
    """
    Former address of the DATS export, kept for the links already shared
    """
    return redirect(
        url_for(
            "export_entity",
            entity_name=entity_name,
            entity_id=entity_id,
            model="dats",
            format="json",
        ),
        code=301,
    )


@app.route("/dcat", methods=["GET"])
def dcat_catalog() -> Response:
    """
    The whole catalogue in DCAT-AP-LU, or plain DCAT-AP when only that profile
    is configured, for the harvesters of open data portals.
    The format is the query parameter format (turtle, jsonld or rdfxml) when
    given, else the one the Accept header prefers, Turtle by default.
    Answers 304 when no record changed since If-Modified-Since.
    @return: the catalogue document, 404 when no catalogue is configured, 400
    for an unknown format
    """
    model_name = catalog_model(app)
    if model_name is None:
        abort(404)
    formats = EXPORT_MODELS[model_name].formats
    format_name = request.args.get("format")
    if format_name:
        serialization_format = next((f for f in formats if f.name == format_name), None)
        if serialization_format is None:
            abort(400, description=f"Format {format_name} is not available")
    else:
        mimetype = request.accept_mimetypes.best_match(
            [f.mimetype for f in formats], default=formats[0].mimetype
        )
        serialization_format = next(f for f in formats if f.mimetype == mimetype)

    content = read_catalog_content()
    if content.last_modified is not None:
        last_modified = content.last_modified.replace(microsecond=0)
        since = request.if_modified_since
        if since is not None and last_modified <= since:
            response = make_response("", 304)
            response.last_modified = last_modified
            response.vary.add("Accept")
            return response
    else:
        last_modified = None

    catalog_url = url_for("dcat_catalog", _external=True)
    exporter = CATALOG_EXPORTERS[model_name]()
    homepage_url = exporter.record_exporter.setting("CATALOG_HOMEPAGE") or url_for(
        "home", _external=True
    )
    graph = exporter.build_catalog(content, catalog_url, homepage_url)
    response = make_response(
        graph.serialize(
            format=RDFLIB_FORMATS[serialization_format.name], auto_compact=True
        )
    )
    response.mimetype = serialization_format.mimetype
    response.vary.add("Accept")
    if last_modified is not None:
        response.last_modified = last_modified
    return response


@app.route("/request_access/<entity_name>/<entity_id>", methods=["GET", "POST"])
def request_access(entity_name: str, entity_id: str) -> Response:
    """
    Form to request access to an entity by email
    display the form for a GET request
    send an email and redirects to the home page for a POST request
    @param entity_name: the type of entity we want access to
    @param entity_id: the id of the dataset the user want to request to
    @return: redirects to / or form
    """
    specified_type = request.args.get("type")
    entity = get_entity(entity_name, entity_id)
    title = f"'{entity.title}'"
    url_submit = url_for("request_access", entity_name=entity_name, entity_id=entity_id)
    kwargs = {
        "entity": entity,
        "entity_name": entity_name,
        "entity_id": entity_id,
        "entity_title": title,
        "url_submit": url_submit,
    }
    handler = get_access_handler(current_user, entity_name)
    if not handler:
        logger.error("no access handler found")
        return (
            render_template(
                "error.html",
                message="Error 400 - No compatible request handlers for this entity",
            ),
            400,
        )
    template = handler.template
    logger.info(
        "Using handler %s with template %s", handler.__class__.__name__, template
    )
    require_login = app.config.get(
        "REQUIRE_LOGIN_ACCESS_REQUEST", True
    ) or handler.requires_logged_in_user(entity)
    if require_login and not current_user.is_authenticated:
        logger.info("Redirecting user to login")
        redirect_url = url_for("login", next=request.full_path)
        return redirect(redirect_url), 302

    # FlaskForm automatically handles request.form and request.files
    form = handler.create_form(entity, None)
    if form is None:
        logger.error(
            "could not build a form for this request: %s, %s", entity_name, entity_id
        )
        return (
            render_template(
                "error.html",
                message="Error 400 - Could not find a form for this dataset",
                explanation="Check if the datasets have been correctly exported",
            ),
            400,
        )
    if specified_type:
        title += f" - {specified_type}"
        url_submit += f"?type={specified_type}"
    if request.method == "POST":
        if not form.validate():
            # the field is absent on the rems forms and set to None once
            # deleted for a logged in user, so hasattr is not enough
            if getattr(form, "recaptcha", None) and form.recaptcha.errors:
                flash("The Captcha response parameter is missing.", category="error")
            logger.info("invalid form")
            return render_template(template, form=form, **kwargs)
        else:
            if current_user.is_authenticated:
                current_user_id = current_user.id
            else:
                current_user_id = "Anonymous"
            try:
                handler.apply(entity, form)
                logger.info(
                    "access request sent for entity %s (%s) - User %s",
                    entity_id,
                    entity_name,
                    current_user_id,
                )
                flash("Access request sent successfully.", category="success")
                return redirect(
                    url_for(
                        "entity_details", entity_name=entity_name, entity_id=entity.id
                    )
                )
            except DataCatalogException as e:
                logger.error(
                    "An exception occurred while applying for access for entity %s (%s) - User %s",
                    entity_id,
                    entity_name,
                    current_user_id,
                    exc_info=e,
                )
                return (
                    render_template(
                        "error.html",
                        message="Error 400 - An error occurred while creating access request",
                    ),
                    400,
                )

    elif request.method == "GET":
        return render_template(template, form=form, **kwargs)


@app.route("/static_plugin/<path:filename>")
def custom_static(filename):
    return send_from_directory(app.config["CUSTOM_STATIC_PATH"], filename)


@app.route("/user/account")
@login_required
def my_account():
    if app.config.get("AUTHENTICATION_METHOD") != "PYOIDC":
        abort(404)
    id_token = (current_user.extra or {}).get("id_token")
    return render_template(
        "my_account.html",
        claims=extract_identity_claims(id_token) if id_token else [],
        accesses=current_user.accesses,
    )


@app.route("/user/my-data-access-requests/<entity_name>")
@login_required
def my_applications(entity_name):
    handler = get_access_handler(current_user, entity_name)
    actions_allowed = handler.ALLOW_USER_ACTIONS
    applications = handler.my_applications()
    entities_with_access = []
    entity_class = app.config["entities"][entity_name]
    for entity_id in current_user.accesses:
        entity = entity_class.query.get(entity_id)
        if entity:
            entities_with_access.append(entity)
    if handler.HIDE_APPROVED:
        # in this case, we remove approved applications from list
        applications = [
            a for a in applications if a.state is not ApplicationState.approved
        ]
    applications = [a for a in applications if a.state is not ApplicationState.closed]
    if any([a.state is None for a in applications]):
        logger.error(
            "An error occurred while loading some applications: Unknown state retrieved"
        )
        flash(
            "An error occurred while loading some applications, please contact your administrator for more "
            "informations",
            "error",
        )

    applications = [
        {
            "id": a.id,
            "ext_id": a.external_id,
            "dataset": a.entity_title,
            "state": a.state.value,
            "creation_date_string": a.creation_date.strftime("%Y-%m-%dT%H:%M:%S"),
            "entity_url": url_for(
                "entity_details",
                entity_id=a.entity_id,
                entity_name=entity_name,
            ),
        }
        for a in applications
        if a.state is not None
    ]
    applications.sort(key=lambda a: a["creation_date_string"], reverse=True)
    # link each request to its page in REMS, so requesters can follow up there
    rems_url = app.config.get("REMS_URL", "").rstrip("/")
    if isinstance(handler, RemsAccessHandler) and rems_url:
        for application in applications:
            application["rems_url"] = f"{rems_url}/application/{application['id']}"
    return render_template(
        "my_applications.html",
        applications=applications,
        entity_name=entity_name,
        entities_with_access=entities_with_access,
        actions_allowed=actions_allowed,
    )


@app.route(
    "/user/my_applications/<entity_name>/<application_id>/close", methods=["POST"]
)
@login_required
def close_application(entity_name, application_id):
    handler = get_access_handler(current_user, entity_name)
    if not handler.ALLOW_USER_ACTIONS:
        return "forbidden", 403
    try:
        result = handler.close_application(application_id)
    except CouldNotCloseApplicationException as e:
        flash("an error occurred, application was not closed", "error")
        logger.error(
            "Error while closing the application %s for user %s and entity_name %s",
            application_id,
            current_user.id,
            entity_name,
            exc_info=e,
        )
        return str(e), 400
    if result is True:
        logger.info(
            "application %s was closed by user %s", application_id, current_user.id
        )
        flash("application was closed", "success")
        return "ok", 200
    else:
        flash("an error occurred, application was not closed", "error")
        logger.error(
            "Error while closing the application %s for user %s and entity_name %s",
            application_id,
            current_user.id,
            entity_name,
        )
        return "error", 400
