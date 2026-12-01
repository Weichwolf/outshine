"""Published evidence for the source payloads used by a reference region."""

from collections.abc import Mapping
from dataclasses import dataclass

from outshine.contracts import immutable


def check_source_pins(receipts, pins):
    if pins is not None:
        for receipt in receipts:
            url = receipt["url"]
            if url not in pins or pins[url] != receipt.get("sha256"):
                raise ValueError(f"Unpinned or changed reference source: {url}")


@dataclass(frozen=True, slots=True)
class SourceCoverage:
    snapshot: str
    receipts: tuple[Mapping, ...]

    @classmethod
    def collect(cls, snapshot, receipts):
        return cls(snapshot, tuple(immutable(receipt) for receipt in receipts))

    @property
    def missing(self):
        return tuple(receipt for receipt in self.receipts if receipt.get("missing"))
