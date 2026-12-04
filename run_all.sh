#!/usr/bin/env bash
# Builds the database from scratch.  Usage: ./run_all.sh [dbname]
set -e
DB="${1:-finance}"

createdb "$DB" 2>/dev/null || echo "(database $DB already exists, rebuilding tables in it)"
python3 generate_statements.py

for f in sql/01_schema.sql sql/02_seed.sql sql/03_load.sql sql/04_views.sql; do
    echo "--> $f"
    psql -d "$DB" -v ON_ERROR_STOP=1 -q -f "$f"
done

echo
echo "Done. Next:  psql -d $DB -f sql/05_analysis.sql"
