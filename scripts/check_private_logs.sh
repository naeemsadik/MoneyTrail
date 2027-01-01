#!/bin/sh
# Searches every log and the whole database for phone numbers, in every way they are written.
# Use:  sh scripts/check_private_logs.sh        (next to docker-compose.yml, while the stack runs)
# It prints only how many lines matched, never the numbers. Exit code 0: nothing found.
set -eu
PHONE='(^|[^0-9A-Za-z])((\+|00)?88[ .()-]{0,2})?01[3-9Xx]([ .()-]{0,2}[0-9Xx]){8}([^0-9A-Za-z]|$)|(^|[^0-9A-Za-z])01[0-9Xx]{9}([^0-9A-Za-z]|$)|(^|[^0-9A-Za-z])01[0-9Xx]{3}[ -][0-9Xx]{6}([^0-9A-Za-z]|$)'
BANGLA='s/০/0/g;s/১/1/g;s/২/2/g;s/৩/3/g;s/৪/4/g;s/৫/5/g;s/৬/6/g;s/৭/7/g;s/৮/8/g;s/৯/9/g'
found=0
check() {
    lines=$(sed "$BANGLA" | grep -Ec "$PHONE" || true)
    echo "$1: $lines line(s) with a phone number"
    [ "$lines" = 0 ] || found=1
}
printf 'call 01XXX-110234\n০১৭১২-৩৪৫৬৭৮\n' | sed "$BANGLA" | grep -Ec "$PHONE" | grep -qx 2 || { echo "The search itself is broken"; exit 2; }
for service in api web db; do docker compose logs --no-color "$service" 2>&1 | check "logs of $service"; done
docker compose exec -T db pg_dump -U golden --data-only golden | check "database"
exit $found
