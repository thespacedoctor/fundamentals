from __future__ import absolute_import

import os

# FALLBACK TERMINAL TYPE FOR CALLERS WITH NO TERM; AN EXISTING TERM IS NEVER CHANGED (NOT A READLINE WORKAROUND)
os.environ.setdefault("TERM", "vt100")

from .__version__ import __version__
from .tools import tools
from .utKit import utKit
from . import times
from . import commonutils
from . import renderer
from . import files
from .fmultiprocess import fmultiprocess
from . import cl_utils
from . import logs
from . import stats
from .daemonise import daemonise
