#!/bin/sh
# hermes-claude-code-sessions: the PermissionRequest hook of Claude Code sessions Hermes starts.
#
# Claude Code passes the request as JSON on stdin. The hook files it as spool/<id>.req (the
# request plus "received_at"), waits for spool/<id>.ans and prints that file unchanged: it is
# the decision. Without an answer within HCCS_HOOK_TIMEOUT seconds (default 600) the hook ends
# without output, and the session shows its normal permission prompt. Both files are removed
# on every end. POSIX sh only; nothing to install on the machine.

spool=$HOME/.local/state/hermes-claude-code-sessions/spool
limit=${HCCS_HOOK_TIMEOUT:-600}
# Only a whole number 1..600 counts (so the hook ends before the settings timeout of 630 s):
# strip leading zeros (no octal), then at most three digits and a range check; else 600.
case $limit in '' | *[!0-9]*) limit=600 ;; esac
limit=${limit#"${limit%%[!0]*}"}
case $limit in '' | ????*) limit=600 ;; esac
[ "$limit" -ge 1 ] && [ "$limit" -le 600 ] 2>/dev/null || limit=600

input=$(cat) || exit 0
input=${input#"${input%%[![:space:]]*}"}
case $input in '{'*) ;; *) exit 0 ;; esac  # not a JSON object: no decision
rest=${input#'{'}
case ${rest#"${rest%%[![:space:]]*}"} in '}'*) sep= ;; *) sep=, ;; esac

# Unique among the requests that wait: no two live processes share a pid.
id=$(date -u +%Y%m%d%H%M%S)-$$
now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
req=$spool/$id.req
ans=$spool/$id.ans
tmp=$spool/$id.req.tmp

umask 077  # tool_input can hold secrets: spool 0700, files 0600
mkdir -p "$spool" 2>/dev/null || exit 0
rm -f "$ans"  # an orphan answer of a killed predecessor with the same id (pid reuse)
trap 'rm -f "$tmp" "$req" "$ans"' EXIT
trap 'exit 0' HUP INT TERM

printf '{"received_at":"%s"%s%s\n' "$now" "$sep" "$rest" >"$tmp" || exit 0
mv -f "$tmp" "$req" || exit 0

started=$(date +%s)
while :; do
  if [ -f "$ans" ]; then
    cat "$ans"
    exit 0
  fi
  [ $(($(date +%s) - started)) -gt "$limit" ] && exit 0
  sleep 0.2 2>/dev/null || sleep 1
done
