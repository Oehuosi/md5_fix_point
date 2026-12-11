"""测试包。

把 ``src/`` 加入 ``sys.path``，这样即使没有 ``pip install -e .``，
也能直接运行::

    python -m unittest discover -s tests -t .
"""

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
