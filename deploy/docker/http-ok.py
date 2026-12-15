#!/usr/bin/env python3
"""Exit 0 when a URL answers with any HTTP status below 500."""
from __future__ import annotations

import sys
import urllib.error
import urllib.request


def main() -> int:
    url = sys.argv[1]
    try:
        urllib.request.urlopen(url, timeout=5)
    except urllib.error.HTTPError as exc:
        return 0 if exc.code < 500 else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
