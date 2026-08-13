import sys
from pathlib import Path

from fgo_assistant.gui import launch

if __name__ == "__main__":
    root = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[2]
    )
    launch(root)
