"""Explicit real-host M6a timing witness; prints no commands, PIDs or paths.

Run from the repository with its Python: tools/check_watcher_scan.py.
This enumerates local process metadata using the real production helper and
its actual environment/containment, without statting any watcher/library root.
It exits nonzero on unknown evidence or missed timing budget; never skips.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from comic_automation.web.watcher_collect import collect_scan


def main(argv=None):
    """Report three real full snapshots through _launch; default target is 3s."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--max-seconds', type=float, default=3.0)
    args = parser.parse_args(argv)
    if not 0 < args.max_seconds <= 5:
        parser.error('max-seconds must be positive and at most five')
    evidence = []
    for _ in range(3):
        start = time.monotonic()
        try:
            scan = collect_scan(start + 5, threading.Event())
            kind, reason = scan.kind, scan.reason
        except Exception:
            kind, reason = 'unknown', 'scan_failed'
        elapsed = time.monotonic() - start
        evidence.append(dict(seconds=round(elapsed, 3), kind=kind, reason=reason,
                             within_target=elapsed < args.max_seconds))
    print(json.dumps({'scope': 'full local process snapshot; production helper/environment',
                      'target_seconds': args.max_seconds, 'measurements': evidence}))
    return 0 if all(row['kind'] != 'unknown' and row['within_target'] for row in evidence) else 1


if __name__ == '__main__':
    raise SystemExit(main())
