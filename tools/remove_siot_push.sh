#!/bin/sh
# Remove the 10 seeded "SIOT submission push" to-dos (ids seed-siot-push-00..09, tag siot-push) from the Hub.
# Deleting needs an app-scope token (the Hub refuses agent/hub tokens for DELETE): put one in GSD_APP_TOKEN.
#   GSD_APP_TOKEN=... sh tools/remove_siot_push.sh
for n in 00 01 02 03 04 05 06 07 08 09; do
  curl -s -o /dev/null -w "seed-siot-push-$n %{http_code}\n" -X DELETE \
    -H "Authorization: Bearer $GSD_APP_TOKEN" "${HUB_URL:-http://nas.local:8787}/api/todos/seed-siot-push-$n"
done
