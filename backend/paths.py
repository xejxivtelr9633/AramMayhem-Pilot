import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The standalone desktop host keeps user settings outside the versioned runtime.
PROFILE = Path(os.environ.get("ARAM_MAYHEM_HOME") or ROOT)
CONFIG = PROFILE / "config"
# Single-file builds keep user-acquired data outside the extracted release.
DATA = Path(os.environ.get("ARAM_MAYHEM_DATA") or ROOT / "data")
DATABASE = DATA / "cache" / "normalized_db.json"
WEB = ROOT / "web"
