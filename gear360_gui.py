"""gear360_gui.py — Desktop GUI for the Gear 360 webcam (launches gear360_webcam.py)."""
import sys

try:
    import tkinter  # noqa: F401
except ImportError:
    print("Tkinter is not available in this Python.\n"
          "  macOS (Homebrew):  brew install python-tk@3.14   (match your Python version),\n"
          "  then delete .venv and re-run so it is recreated.")
    sys.exit(1)

from gui.app import main

if __name__ == "__main__":
    main()
