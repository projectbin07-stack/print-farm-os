"""Entry point of the frozen Windows build. Double-clicked (no arguments) it serves and opens
the browser; with arguments it is the normal ``print-farm-os`` command line."""

import sys

from print_farm_os.cli import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["serve", "--open"]))
