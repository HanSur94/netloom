"""Compatibility shim: the parser lives in netloomcore.sexpr (v6 domain package).

scripts/netloom tools keep `import kicad_sexpr`; this module re-exports the
public names and helpers of netloomcore.sexpr unchanged.
"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from netloomcore import sexpr as _impl  # noqa: E402

globals().update({k: v for k, v in vars(_impl).items() if not k.startswith("__")})
