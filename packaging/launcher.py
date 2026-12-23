# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""What the Windows app runs when it's double-clicked. It's built by packaging/build-windows.ps1."""
import sys

from photoharness.cli import main

if __name__ == "__main__":
    code = main()
    if code and getattr(sys, "frozen", False) and sys.stdin and sys.stdin.isatty():
        input("\nPress Enter to close this window.")  # otherwise the message would vanish with the window
    sys.exit(code)
