# cli/core 供 cli/ 下脚本使用（避免与 src/utils 重名冲突）。
import sys
from pathlib import Path

_core_dir = Path(__file__).resolve().parent
if str(_core_dir) not in sys.path:
    sys.path.insert(0, str(_core_dir))

from . import url_kind  # noqa: F401
from . import state     # noqa: F401
