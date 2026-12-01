"""Load the standalone client without importing Home Assistant on Windows."""
from pathlib import Path
import sys
import types

PACKAGE = Path(__file__).resolve().parents[1] / "custom_components" / "dvs_local"
module = types.ModuleType("dvs_client")
module.__path__ = [str(PACKAGE)]
sys.modules["dvs_client"] = module
