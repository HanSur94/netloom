"""Old names (eda-view, EDA_*, ~/.eda-view, .eda-*) -> Netloom; see
netloomcore/legacy.py. Imported for its side effect by every script that
reads the environment or the settings folder."""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from netloomcore.legacy import adopt_env, adopt_project, home, state_paths  # noqa: E402,F401
