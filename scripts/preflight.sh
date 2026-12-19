#!/usr/bin/env bash
# Pre-flight checks before launching a PLE eval batch. Fails fast so a bad
# session ends in a clean error instead of a full disk.
set -u
MIN_GB=40
fail() { echo "PREFLIGHT FAIL: $1"; exit 1; }

docker info >/dev/null 2>&1 || fail "Docker daemon is not running (open Docker Desktop and wait)."

avail_gb=$(($(df -k /System/Volumes/Data | awk 'NR==2 {print $4}') / 1024 / 1024))
echo "disk: ${avail_gb} GB free on /System/Volumes/Data"
[ "$avail_gb" -ge "$MIN_GB" ] || fail "only ${avail_gb} GB free, need >= ${MIN_GB} GB before building (prune docker, compact Docker.raw)."

[ -r "$HOME/.plekey2" ] || fail "~/.plekey2 is missing."
KEY=$(cat "$HOME/.plekey2")
code=$(curl -s -o /dev/null -w '%{http_code}' -H "x-goog-api-key: $KEY" https://generativelanguage.googleapis.com/v1beta/models)
echo "key: auth HTTP $code"
[ "$code" = "200" ] || fail "Gemini key check returned HTTP $code, expected 200."

probe=$(docker container run --rm alpine:3.23.4@sha256:5b10f432ef3da1b8d4c7eb6c487f2f5a8f096bc91145e68878dd4a5019afde11 sh -c "zcat /proc/config.gz 2>/dev/null | grep -E '^CONFIG_NFT_FIB_INET'" || true)
echo "probe: ${probe:-<empty>}"
[ "$probe" = "CONFIG_NFT_FIB_INET=y" ] || fail "kernel probe did not report CONFIG_NFT_FIB_INET=y (Harbor would misreport no-network)."

echo "PREFLIGHT OK - safe to launch eval."
