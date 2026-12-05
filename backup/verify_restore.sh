#!/bin/sh
# Execute SOMENTE com RESTORE_TEST_DATABASE_URL apontando para banco vazio e isolado.
set -eu
: "${RESTORE_TEST_DATABASE_URL:?Informe o banco isolado de teste}"
: "${BACKUP_FILE:?Informe o arquivo .dump baixado do destino externo}"
pg_restore --list "$BACKUP_FILE" >/dev/null
pg_restore --exit-on-error --no-owner --no-privileges --dbname="$RESTORE_TEST_DATABASE_URL" "$BACKUP_FILE"
