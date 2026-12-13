"""Session operations: the book shown in the bottom panel's «Операции» tab.

The panel lives in :mod:`volna.operations.panel`; it is not imported here, so
the model stays usable without GTK.
"""

from .model import Operation, OperationBook, OperationState

__all__ = ["Operation", "OperationBook", "OperationState"]
