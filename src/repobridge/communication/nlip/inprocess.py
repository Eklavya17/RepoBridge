"""NLIP in-process transport (option B): agents in one Python process talk in NLIP messages.

Each request and reply is encoded as an NLIP (ECMA-430) message and decoded again, exactly
as over HTTP, but it is handed to the handler as a function call: no server, no network.

    transport = InProcessNLIPTransport(scout_handler)
    reply = transport.request(work_order_envelope)
"""

import json
import time

from repobridge.communication.envelope import Envelope, check_correlation
from repobridge.communication.nlip.codec import from_nlip, nlip_from_wire, nlip_to_wire, to_nlip
from repobridge.communication.transport import Handler, TransportStats, safe_handle


class InProcessNLIPTransport:
    name = "nlip-inproc"

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.stats = TransportStats()

    def request(self, envelope: Envelope) -> Envelope:
        start = time.perf_counter()
        wire_out = nlip_to_wire(to_nlip(envelope))
        received = from_nlip(nlip_from_wire(json.loads(wire_out)))
        wire_in = nlip_to_wire(to_nlip(safe_handle(self.handler, received)))
        reply = from_nlip(nlip_from_wire(json.loads(wire_in)))
        self.stats.record(
            len(wire_out.encode()), len(wire_in.encode()), time.perf_counter() - start
        )
        check_correlation(envelope, reply)
        return reply
