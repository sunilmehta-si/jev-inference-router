#!/usr/bin/env bash
# Starts the image the way it should be run, as another user on a read-only file system without
# capabilities, and asks it a question. usage: e2e/container.sh IMAGE
set -euo pipefail
image=$1 name=jev-router-e2e url=http://127.0.0.1:18100
trap 'docker logs "$name" 2>&1 | tail -20; docker rm --force "$name" > /dev/null' EXIT
fail() { echo "FAIL $*"; exit 1; }

docker run --detach --name "$name" --read-only --cap-drop ALL --security-opt no-new-privileges \
  --user 12345 --publish 127.0.0.1:18100:8100 --env ROUTER_API_KEY=made-up-for-this-run \
  --health-interval 1s "$image" > /dev/null
for _ in $(seq 60); do curl -sf "$url/healthz" > /dev/null && break; sleep 0.5; done

ask() { curl -s -o /dev/stdout -w '\n%{http_code}' "$url$1" -H "Authorization: Bearer $2" --json "$3"; }
question='{"question": "How do I set up this router?"}'
[ "$(ask /api/chat wrong "$question" | tail -1)" = 401 ] || fail "a wrong key is not refused"
answer=$(ask /api/chat made-up-for-this-run "$question")
grep -q '"route":"retrieve"' <<< "$answer" || fail "unexpected answer: $answer"
echo "ok   a question with the key, and 401 without it"

stream=$(ask /api/chat/stream made-up-for-this-run "$question")
grep -q '"type": "done"' <<< "$stream" || fail "the stream did not finish: $stream"
echo "ok   a streamed answer"

for _ in $(seq 20); do
  health=$(docker inspect --format '{{.State.Health.Status}}' "$name")
  [ "$health" = healthy ] && break
  sleep 0.5
done
[ "$health" = healthy ] || fail "the health check says $health"
echo "ok   the image's own health check"

docker stop --time 20 "$name" > /dev/null
code=$(docker inspect --format '{{.State.ExitCode}}' "$name")
[ "$code" = 0 ] || fail "stopping it gave exit code $code"
echo "ok   it stops cleanly"
