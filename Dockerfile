# syntax=docker/dockerfile:1

# Image versions are pinned to an exact tag and its digest. Keep the uv version
# the same as pyproject.toml's [tool.uv] required-version (CI reads it from there).
ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG NODE_IMAGE=node:24.23.0-bookworm-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af

FROM ${UV_IMAGE} AS uv

# Webpack build of the React components into datacatalog/static/js/react/bundle.js
FROM ${NODE_IMAGE} AS assets
WORKDIR /build/datacatalog/static/vendor
COPY datacatalog/static/vendor/package.json datacatalog/static/vendor/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY datacatalog/static/vendor/ ./
RUN npm run build

# Python environment in /opt/venv, with the compilers and headers python-ldap needs
FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv /uv /uvx /usr/local/bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    DATACATALOG_ENV=docker \
    PATH="/opt/venv/bin:$PATH"
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        build-essential \
        git \
        libldap2-dev \
        libsasl2-dev && \
    rm -rf /var/lib/apt/lists/*
WORKDIR /code

# Dependencies first, in their own layer, so a source change does not reinstall them
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

COPY . /code/
COPY --from=assets /build/datacatalog/static/js/react/bundle.js /code/datacatalog/static/js/react/bundle.js
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

RUN cp datacatalog/settings.py.template datacatalog/settings.py && \
    flask assets build

# Runtime: the environment, the sources and built assets, and the libraries they load
FROM ${PYTHON_IMAGE}
ENV PYTHONUNBUFFERED=1 \
    DATACATALOG_ENV=docker \
    PATH="/opt/venv/bin:$PATH"
# libldap and libsasl2 for python-ldap, Pango, Cairo and GDK-Pixbuf for WeasyPrint,
# LibreOffice Writer for the DOCX to PDF conversion, curl for the health check
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        curl \
        fonts-dejavu-core \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        libldap-2.5-0 \
        libpango-1.0-0 \
        libpangocairo-1.0-0 \
        libpangoft2-1.0-0 \
        libreoffice-writer \
        libsasl2-2 \
        shared-mime-info && \
    rm -rf /var/lib/apt/lists/* && \
    useradd --create-home datacat

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder --chown=datacat:datacat /code /code
WORKDIR /code
USER datacat

EXPOSE 5023

CMD ["gunicorn", "--bind", "0.0.0.0:5023", "--workers", "2", "--timeout", "600", "datacatalog:app"]

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:5023 || exit 1
