"""
Bootstrap: inject repo-local .packages/ into sys.path so Python finds
dependencies installed via  pip install --target .packages/
(used when HOME is quota-limited and pip cannot write to ~/.local/).

Import this as the very first line of any entry-point script:
    import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[N] / '.packages'))

Or simply:
    from _bootstrap import *   # noqa — only has side effects
"""
import sys
from pathlib import Path

# Walk up from this file to find the repo root (.packages/ sibling of skills/)
_here = Path(__file__).resolve()
for _parent in _here.parents:
    _pkg = _parent / ".packages"
    if _pkg.is_dir():
        _pkg_str = str(_pkg)
        if _pkg_str not in sys.path:
            sys.path.insert(0, _pkg_str)
        break
