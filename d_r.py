#!/usr/bin/env python3
# Copyright Ryan O'Connor 2026

"""Entry point for discovery radio.

The implementation lives in the `discovery_radio` package; this stays a thin
launcher so `python3 d_r.py` keeps working.
"""

import sys

from discovery_radio.app import main

if __name__ == "__main__":
    sys.exit(main())
