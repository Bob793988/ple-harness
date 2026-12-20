#!/usr/bin/env bash
# Pre-flight checks before launching a PLE eval batch. Fails fast so a bad
# session ends in a clean error instead of a full disk.
set -u
MIN_HOST_GB=40
MIN_VM_GB=25
PROBE_IMG="alpine:3.23.4@sha256:5b10f432ef3da1b8d4c7eb6c487f2f5a8f096bc91145e68878dd4a5019afde11"
fail() { echo "PREFLIGHT FAIL: $1"; exit 1; }

# 1. Docker daemon
docker info >/dev/null 2>&1 || fail "Docker daemon is not running (open Docker Desktop and wait)."

# 2. Host disk
host_gb=$(($(df -k /System/Volumes/Data | awk 'NR==2 {print $4}') / 1024 / 1024))
echo "host disk: ${host_gb} GB free on /System/Volumes/Data"
[ "$host_gb" -ge "$MIN_HOST_GB" ] || fail "host has only ${host_gb} GB free, need >= ${MIN_HOST_GB} GB (run: docker builder prune -af)."

# 3. VM disk (inside Docker.raw, capped by Docker Desktop virtual disk limit)
vm_gb=$(docker container run --rm "$PROBE_IMG" df -k / 2>/dev/null | awk 'NR==2 {print int($4/1024/1024)}')
echo "vm disk: ${vm_gb:-?} GB free inside Docker VM"
[ -n "$vm_gb" ] && [ "$vm_gb" -ge "$MIN_VM_GB" ] || fail "Docker VM has only ${vm_gb:-?} GB free, need >= ${MIN_VM_GB} GB (run: docker builder prune -af)."
margin=$((host_gb - ${vm_gb:-0}))
echo "disk margin: ${margin} GB (host free minus VM free = worst-case host headroom)"
[ "$margin" -ge 20 ] || fail "worst-case host headroom is only ${margin} GB, need >= 20 GB: prune inside the VM (docker builder prune -af, docker image prune -af) or shrink the Docker Desktop virtual disk limit before building."
[ "${vm_gb:-0}" -le 70 ] || echo "WARN: VM reports ${vm_gb} GB free, above the ~64 GB cap: the virtual disk limit looks unset; host can still be swallowed by builds."

# 4. Time Machine local snapshots (warning only: they pin freed blocks)
snaps=$(tmutil listlocalsnapshots / 2>/dev/null | grep -c 'com.apple' || true)
[ "$snaps" -eq 0 ] || echo "WARN: ${snaps} local TM snapshot(s) present (run: tmutil thinlocalsnapshots / 999999999999 4)."

# 5. Gemini key (models list: does not consume generateContent quota)
[ -r "$HOME/.plekey2" ] || fail "~/.plekey2 is missing."
KEY=$(cat "$HOME/.plekey2")
code=$(curl -s --max-time 15 -o /dev/null -w '%{http_code}' -H "x-goog-api-key: $KEY" https://generativelanguage.googleapis.com/v1beta/models)
unset KEY
echo "key: auth HTTP $code"
[ "$code" = "200" ] || fail "Gemini key check returned HTTP $code, expected 200."

# 6. Kernel probe for Harbor network detection
probe=$(docker container run --rm "$PROBE_IMG" sh -c "zcat /proc/config.gz 2>/dev/null | grep -E '^CONFIG_NFT_FIB_INET'" || true)
echo "probe: ${probe:-<empty>}"
[ "$probe" = "CONFIG_NFT_FIB_INET=y" ] || fail "kernel probe did not report CONFIG_NFT_FIB_INET=y (Harbor would misreport no-network)."

echo "PREFLIGHT OK - safe to launch eval."
