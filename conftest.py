# Make the repository root importable when pytest is invoked as a bare
# `pytest` command (python -m pytest adds the working directory itself).
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
