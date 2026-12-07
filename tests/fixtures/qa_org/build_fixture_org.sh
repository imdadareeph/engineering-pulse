#!/usr/bin/env bash
# Builds deterministic local git fixture repos for the QA answer-key org.
# Usage: tests/fixtures/qa_org/build_fixture_org.sh <out_dir>
# The canary written into svc-notify is EPCANARY- plus the hex in canary_token.txt.
# The Python builder reads that file; this script does not inline the token.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$DIR/build_fixture_org.py" "${1:?usage: build_fixture_org.sh <output_dir> (e.g. /tmp/ep-fixture-org)}"
