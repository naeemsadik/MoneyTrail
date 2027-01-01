#!/usr/bin/env bash
# Searches every log and the whole database for what must never be there:
#   - phone numbers, in every way they are written
#   - bank tokens and one-time codes
#   - our own keys and passwords
# Use:  bash scripts/check_private_logs.sh                  next to docker-compose.yml, while the stack runs
#       bash scripts/check_private_logs.sh API WEB DB       on a server: the names of the three containers
# It prints only how many lines matched, never the lines. Exit code 0: nothing found.
set -euo pipefail
api=${1:-$(docker compose ps -q api)}
web=${2:-$(docker compose ps -q web)}
db=${3:-$(docker compose ps -q db)}

PHONE='(^|[^0-9A-Za-z])((\+|00)?88[ .()-]{0,2})?01[3-9Xx]([ .()-]{0,2}[0-9Xx]){8}([^0-9A-Za-z]|$)|(^|[^0-9A-Za-z])01[0-9Xx]{9}([^0-9A-Za-z]|$)|(^|[^0-9A-Za-z])01[0-9Xx]{3}[ -][0-9Xx]{6}([^0-9A-Za-z]|$)'
TOKEN_OR_CODE='"(token|code)\\*": *\\*"[^"\\]{4,}'
# Bangla digits, as letters and as PostgreSQL writes them in binary columns.
BANGLA='s/০/0/g;s/১/1/g;s/২/2/g;s/৩/3/g;s/৪/4/g;s/৫/5/g;s/৬/6/g;s/৭/7/g;s/৮/8/g;s/৯/9/g'
octal=(246 247 250 251 252 253 254 255 256 257)
for digit in "${!octal[@]}"; do BANGLA+=";s/\\\\340\\\\247\\\\${octal[$digit]}/$digit/g"; done
BANGLA+=';s/\\[0-7][0-7][0-7]/ /g'   # the other bytes that are not text, so that they do not touch a number

# Our own secrets, read from the running service. Short values are left out: they are ordinary words.
secrets=$(docker exec "$api" sh -c '
    for name in OPENAI_API_KEY ADMIN_PASSWORD BCB_PASSWORD NEON_PASSWORD; do printenv $name; done
    printenv CITY_CONNECTIONS | grep -o "\"key\":\"[^\"]*" | cut -d\" -f4
    cat "$PRIVACY_SECRET_FILE"; echo; cut -d: -f5 "$PGPASSFILE"; true' 2>/dev/null | tr -d '\r' | awk 'length >= 8')
[ -n "$secrets" ] || { echo "Could not read the service's own secrets to search for them"; exit 2; }

count() { grep -c "$@" || true; }
found=0
check() {
    local text phones codes keys
    text=$(sed "$BANGLA" | tr -d '\0')
    phones=$(count -E "$PHONE" <<<"$text")
    codes=$(count -E "$TOKEN_OR_CODE" <<<"$text")
    keys=$(count -F -f <(echo "$secrets") <<<"$text")
    echo "$1: $(wc -l <<<"$text") lines, $phones with a phone number, $codes with a token or code, $keys with a key or password"
    [ "$phones$codes$keys" = 000 ] || found=1
}

# First prove that the search can find something.
proof=$(printf '%s\n' 'call 01XXX-110234' '০১৭১২-৩৪৫৬৭৮' '\340\247\246\340\247\247712345678' '\25301712345678' '{"code": "123456"}' "key=$(head -1 <<<"$secrets")" | check proof)
[ "$proof" = "proof: 6 lines, 4 with a phone number, 1 with a token or code, 1 with a key or password" ] || { echo "The search itself is broken"; exit 2; }

check "log of api" < <(docker logs "$api" 2>&1)
check "log of web" < <(docker logs "$web" 2>&1)
check "log of db" < <(docker logs "$db" 2>&1)
check "database" < <(docker exec "$db" pg_dump -U golden --data-only golden)
check "saved graph states" < <(docker exec "$db" psql -U golden -At golden -c "
    SELECT encode(blob, 'escape') FROM checkpoint_blobs WHERE blob IS NOT NULL
    UNION ALL SELECT encode(blob, 'escape') FROM checkpoint_writes")
echo "bank tokens still kept: $(docker exec "$db" psql -U golden -At golden -c 'SELECT count(token) FROM run_banks')"
exit $found
