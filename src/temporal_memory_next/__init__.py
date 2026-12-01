"""Independent next-generation TemporalMemory backend.

This package intentionally does not import the legacy ``temporal_memory``
package.  It is built and tested as a separate application until a final
cutover is approved.
"""

__version__ = "0.2.0a1"

from .application.contracts import AnswerResult, QueryRequest, WriteResult
from .application.write import WriteApplication
from .adapters.sqlite import SQLiteStore

__all__ = [
    "AnswerResult",
    "QueryRequest",
    "SQLiteStore",
    "WriteApplication",
    "WriteResult",
]
