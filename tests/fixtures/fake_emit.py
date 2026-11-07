"""Fake _vendor/harness/emit.py: records events locally instead of POSTing them.

Appends {"t", "category", "type", "payload", "source", "correlation_id"} to
$HOME/emit-events.jsonl. Never raises (a failed record is reported on stderr),
never touches the network.
"""
import json
import os
import sys
import time


def emit(*args, **kwargs):
    try:
        rec = {
            "t": time.time(),
            "category": args[0] if len(args) > 0 else kwargs.get("category"),
            "type": args[1] if len(args) > 1 else kwargs.get("type_"),
            "payload": args[2] if len(args) > 2 else kwargs.get("payload"),
            "source": kwargs.get("source"),
            "correlation_id": kwargs.get("correlation_id"),
        }
        path = os.path.join(os.environ.get("HOME", ""), "emit-events.jsonl")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except Exception as e:  # never raise (the real emit contract); say why on stderr instead
        sys.stderr.write("fake_emit: event not recorded (%s)\n" % type(e).__name__)
    return None
