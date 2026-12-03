#!/usr/bin/env bash
# Fails when a tracked (or staged) file looks like it holds a secret. Runs in CI and before every commit you make.
# Deliberately simple and dependency free; it is a safety net, not a replacement for keeping secrets out of the repo.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

pattern='(-----BEGIN [A-Z ]*PRIVATE KEY-----|zapikey=[A-Za-z0-9]{8,}|bot[0-9]{6,}:[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|(password|passwd|secret|api[_-]?key|token)[A-Za-z0-9_]*["'"'"']? *[:=] *["'"'"'][^"'"'"' $<{][^"'"'"']{7,}["'"'"'])'

files=$(git ls-files --cached --others --exclude-standard | grep -v -E '^(scripts/check_secrets\.sh|uv\.lock)$' || true)
[ -z "$files" ] && exit 0

# A `secret_ref` line is a reference (env:NAME or keychain:NAME), not a secret, so it is not a finding.
# A line ending in `# secret-scan: allow` is a deliberate fake value in a test.
# shellcheck disable=SC2086
hits=$(grep -I -n -E -i "$pattern" $files 2>/dev/null | grep -v -e 'secret_ref' -e 'secret-scan: allow' || true)
if [ -n "$hits" ]; then
  echo "Possible secret(s) found (move them to a .env file or the keychain, and use a secret_ref):" >&2
  echo "$hits" | sed -E 's/(:[0-9]+:).{0,60}.*/\1 <line hidden>/' >&2
  exit 1
fi
echo "no secrets found in $(echo "$files" | wc -l | tr -d ' ') files"
