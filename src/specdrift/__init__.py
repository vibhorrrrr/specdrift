"""specdrift: spot breaking changes in an upstream API and fix the client code that uses them."""

from .diff import Change, diff
from .spec import Spec, load

__version__ = "0.1.0"
__all__ = ["Change", "Spec", "diff", "load", "__version__"]
