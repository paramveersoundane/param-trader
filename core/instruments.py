"""Instruments we work with. Add more here (IDs come from Dhan's instrument list)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Instrument:
    name: str
    security_id: str
    exchange_segment: str
    instrument_type: str


# Nifty 50 index: security id 13 on the index segment (as in Dhan's own examples).
NIFTY = Instrument("NIFTY", "13", "IDX_I", "INDEX")

INSTRUMENTS = {"nifty": NIFTY}


def get(name: str) -> Instrument:
    try:
        return INSTRUMENTS[name.lower()]
    except KeyError:
        known = ", ".join(sorted(INSTRUMENTS))
        raise KeyError(f"Unknown instrument '{name}'. Known: {known}") from None
