"""Reference indexer for the RFP 5 attribution interface (M3).

Rebuilds per-stream attribution from Filecoin Pay settlement logs alone, so a
reader can recompute a stream's share without trusting the writer:

    logs -> events.RailCreated / events.RailSettled
         -> railmap.RailRegistry           (rail -> payer, operator, token)
         -> attrib.attribute_logs          (per stream: volume, fees, clients, retention)
         -> attrib.weights                 (the same normalise + cap as the model)
         -> Attributed(streamId, payer, operator, volumeUsd, feeUsd, epoch)

Everything is a pure function of the logs and a parameter file. There are no
network calls, no third-party dependencies (keccak is implemented here), and no
state outside the checkpoint the caller chooses to keep.
"""

from .events import RailCreated, RailSettled, decode_log
from .replay import LogStore
from .railmap import RailRegistry
from .attrib import Params, StreamBinding, attribute_logs, weights

__all__ = [
    "RailCreated",
    "RailSettled",
    "decode_log",
    "LogStore",
    "RailRegistry",
    "Params",
    "StreamBinding",
    "attribute_logs",
    "weights",
]
