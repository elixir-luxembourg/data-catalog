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
datacatalog.urls
-------------------

Absolute URLs of the catalogue built from the BASE_URL setting.
"""

from flask import url_for

from . import app


def base_url() -> str:
    """
    The catalogue's root URL, without a trailing slash, from BASE_URL.
    BASE_URL may be a full URL ("https://host") or a bare host ("host"), in which
    case SCHEME (or PREFERRED_URL_SCHEME) is added. Without BASE_URL, the URL of the
    home page is used (it needs a request, or SERVER_NAME outside one).
    """
    configured = (app.config.get("BASE_URL") or "").strip().rstrip("/")
    if not configured:
        return url_for("home", _external=True).rstrip("/")
    if "://" not in configured:
        scheme = app.config.get("SCHEME") or app.config.get(
            "PREFERRED_URL_SCHEME", "http"
        )
        configured = f"{scheme}://{configured.lstrip('/')}"
    return configured
