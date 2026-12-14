"""命令行入口（薄壳）：真正的实现在 `src/draft/router.py`。

搬家的原因：管线要能直接对「挪脚后的网络」出草稿，不能被 `tools/` 挡住 import。
这个壳只为两件事留着：命令行用法不变，`tests/test_draft.py` 一字不改仍能跑。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.draft.router import (  # noqa: E402,F401
    Grid,
    draft,
    main,
    svg_of,
)

if __name__ == "__main__":
    raise SystemExit(main())
