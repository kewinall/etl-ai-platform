#!/bin/sh
# Real HTTP transfer and parser proof at the approved CSV/XLSX byte ceilings.
set -eu
cd "$(dirname "$0")/.."
test -f "${ETL_AI_CAPACITY_CSV:-.state/p2-parser/capacity.csv}"
test -f "${ETL_AI_CAPACITY_XLSX:-.state/p2-xlsx/capacity.xlsx}"
ETL_AI_BROWSER_SCENARIO=capacity sh scripts/test_browser.sh
