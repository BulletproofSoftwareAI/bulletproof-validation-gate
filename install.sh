#!/usr/bin/env bash
# Print the Claude Code hook registration for a MANUAL install (managed settings,
# hardened launchers, or no plugin system), with absolute paths filled in.
# Plugin users do not need this: /plugin install registers both hooks.
# Nothing is written; copy the output into the "hooks" section yourself.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
MAIN="$DIR/completion_claim_gate.py"
SUB="$DIR/subagent_completion_gate.py"
for f in "$MAIN" "$SUB" "$DIR/stop_chain.py" "$DIR/vendor/VENDORED.json"; do
  [ -f "$f" ] || { echo "missing: $f" >&2; exit 1; }
done
# Every vendored bulletproof-core file VENDORED.json records must be present.
python3 - "$DIR/vendor" <<'PY' || exit 1
import json, os, sys
vendor = sys.argv[1]
with open(os.path.join(vendor, "VENDORED.json")) as fh:
    files = json.load(fh)["files"]
missing = [rel for rel in sorted(files) if not os.path.isfile(os.path.join(vendor, rel))]
for rel in missing:
    sys.stderr.write("missing: %s\n" % os.path.join(vendor, rel))
sys.exit(1 if missing else 0)
PY
cat <<JSON
Add these to the "hooks" section of ~/.claude/settings.json (or managed-settings.json).
Hook timeouts are in SECONDS; the Stop gate needs at least 90.

  "Stop": [
    { "hooks": [{ "type": "command",
      "command": "python3 '$MAIN'",
      "timeout": 90 }] }
  ],
  "SubagentStop": [
    { "hooks": [{ "type": "command",
      "command": "python3 '$SUB'",
      "timeout": 330 }] }
  ]

Keep the three .py files and the vendor/ directory together: the gates import
stop_chain.py (and the subagent gate imports completion_claim_gate.py) from their own
directory, and the Stop gate's done-check logic is the bulletproof-core copy in vendor/.
Without vendor/ the Stop gate refuses every done-claim and says why.

Without a judge the Stop gate still refuses done-claims that show no evidence
(a command with its output, a test result, a URL with a status, or a file:line),
and logs one "deeper check off" line. For the deeper check, add a judge backend:
Ollama running locally with a verifier model, or a logged-in claude CLI
(VALIDATION_GATE_JUDGE; README "Choosing a judge backend"), e.g.:
  ollama pull llama3.2:3b      # default
  ollama pull gemma4:26b       # recommended; set OLLAMA_VERIFIER_MODEL=gemma4:26b

Settings: environment variables, or a JSON config file at
  $DIR/validation-gate.json            (administrator, next to the gates), or
  \${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate/config.json   (per user).
See README.md "Configuration" and config.example.json.
JSON
