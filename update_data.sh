#!/usr/bin/env bash
# Rebuild the Solr index from the data sources, then the exports and sitemaps.
#
# Runs from the project's own .venv (created by `uv sync`) with full paths only,
# so it works from cron's minimal PATH without an activated virtualenv.
# DATACATALOG_ENV must be set by the caller (dev, prod...), for example in the crontab:
#   0 3 * * * DATACATALOG_ENV=prod /home/datacat/datacatalog/update_data.sh >> /home/datacat/update_data.log 2>&1
# Stops at the first failing step.
set -euo pipefail

: "${DATACATALOG_ENV:?set DATACATALOG_ENV (dev, prod...) before running this script}"
export DATACATALOG_ENV

cd "$(dirname "${BASH_SOURCE[0]}")"
export FLASK_APP=app.py
flask=.venv/bin/flask

echo "CLEARING INDEX"
"$flask" indexer clear all
"$flask" indexer commit
echo "REINDEXING COHORTS"
"$flask" indexer init
"$flask" indexer update
"$flask" import entities Daisy project
"$flask" import entities Daisy dataset
"$flask" import entities Dats project
"$flask" import entities Dats study
"$flask" import entities Dats dataset
"$flask" indexer extend project
"$flask" indexer extend study
"$flask" indexer extend dataset
"$flask" indexer commit
echo "EXPORT ENTITIES"
"$flask" export entities Rems dataset
echo "GENERATE SITEMAPS"
"$flask" generate_sitemaps
echo "CLEARING CACHE"
"$flask" clear_cache
