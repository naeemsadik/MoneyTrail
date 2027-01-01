#!/bin/sh
# Makes the secrets of this stack on the first start, then starts PostgreSQL as usual.
# They live in the volume `secrets`, which only `db` and `api` can open. Nobody has to choose or copy a password.
# A value given in the environment is used instead, but only on the first start: after that the files are the truth.
set -eu
umask 077
random() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }

if [ ! -s /secrets/privacy_secret ]; then
    printf %s "${PRIVACY_SECRET:-$(random)}" > /secrets/privacy_secret
fi

if [ ! -s /secrets/postgres_password ]; then
    password=${POSTGRES_PASSWORD:-$(random)}
    if [ -s "$PGDATA/PG_VERSION" ]; then      # a database from before this file: it has to learn the password
        quoted=$(printf %s "$password" | sed "s/'/''/g")
        echo "ALTER USER golden PASSWORD '$quoted'" | su postgres -s /bin/sh -c "postgres --single -D '$PGDATA' postgres" > /dev/null
    fi
    # The same password in the format that every PostgreSQL client reads by itself.
    printf '*:*:*:golden:%s\n' "$(printf %s "$password" | sed 's/[\\:]/\\&/g')" > /secrets/pgpass
    printf %s "$password" > /secrets/postgres_password
fi
chown postgres /secrets /secrets/postgres_password

unset POSTGRES_PASSWORD PRIVACY_SECRET
export POSTGRES_PASSWORD_FILE=/secrets/postgres_password
exec docker-entrypoint.sh "$@"
