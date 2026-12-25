"""E.ON Energidistribution: open endpoint and the shape of its live responses (issue #38)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.eltariff.api.models import ServerInfo, TariffCollection
from custom_components.eltariff.api.schedule import resolve_current_snapshot
from custom_components.eltariff.const import KNOWN_DSOS

TZ = ZoneInfo("Europe/Stockholm")
PERIOD = {"fromIncluding": "2026-01-01", "toExcluding": "2199-12-31"}


def _energy(id_: str, type_: str, reference: str, price: dict, spot: dict) -> dict:
    return {
        "id": id_,
        "name": id_,
        "description": "",
        "type": type_,
        "reference": reference,
        "validPeriod": PERIOD,
        "price": price,
        "unit": "kWh",
        "spotPriceSettings": spot,
    }


def _collection() -> TariffCollection:
    """A trimmed tariff using E.ON's conventions: unused objects are ``{}``, not null."""
    return TariffCollection.from_dict(
        {
            "tariffs": [
                {
                    "id": "EON-TEST",
                    "name": "Test tariff",
                    "validPeriod": PERIOD,
                    "timeZone": "Europe/Stockholm",
                    "lastUpdated": "2026-10-25T00:00:00",
                    "billingPeriod": "P1M",
                    "energyPrice": {
                        "id": "energy",
                        "components": [
                            _energy(
                                "tax",
                                "fixed",
                                "tax",
                                {"priceExVat": 0.36, "priceIncVat": 0.45, "currency": "SEK"},
                                {},
                            ),
                            _energy(
                                "transfer",
                                "fixed",
                                "fixed",
                                {"priceExVat": 0.5376, "priceIncVat": 0.672, "currency": "SEK"},
                                {},
                            ),
                            _energy(
                                "spot",
                                "spot",
                                "spot",
                                {},
                                {"multiplier": 0.05, "currency": "SEK"},
                            ),
                        ],
                    },
                }
            ],
            "calendarPatterns": [{"reference": "P1Y"}],
        }
    )


def test_eon_does_not_ask_for_a_key():
    dso = KNOWN_DSOS["eon_energidistribution"]
    assert not dso.get("requires_auth")
    assert dso["base_url"] == "https://api.apps.eon.se/finance-service/api/v1/grid"


def test_eon_keeps_key_header_for_existing_entries():
    """Entries set up with a key must not start sending it as a Bearer token."""
    dso = KNOWN_DSOS["eon_energidistribution"]
    assert dso["auth_header"] == "Ocp-Apim-Subscription-Key"
    assert dso["auth_scheme"] is None


def test_empty_objects_are_treated_as_absent():
    tax, _transfer, spot = _collection().tariffs[0].energy_price.components
    assert tax.spot_price_settings is None
    assert spot.price.price_ex_vat == 0.0
    assert spot.price.price_inc_vat == 0.0
    assert spot.spot_price_settings.multiplier == 0.05


def test_eon_tariff_resolves_to_a_snapshot():
    collection = _collection()
    snapshot = resolve_current_snapshot(
        collection.tariffs[0], collection, datetime(2026, 12, 25, 12, tzinfo=TZ)
    )
    total = sum(c.price.price_inc_vat for c in snapshot.active_energy_components)
    assert total == pytest.approx(1.122)


def test_info_accepts_eon_field_names():
    info = ServerInfo.from_dict(
        {"timeZone": "Europe/Oslo", "lastUpdated": "2026-12-25T06:06:58.433"}
    )
    assert info.timezone == "Europe/Oslo"
    assert info.tariff_data_last_updated == datetime(2026, 12, 25, 6, 6, 58, 433000)


def test_info_prefers_specified_field_names():
    info = ServerInfo.from_dict(
        {
            "timezone": "Europe/Stockholm",
            "timeZone": "Europe/Oslo",
            "tariffDataLastUpdated": "2026-01-02T00:00:00",
            "lastUpdated": "2026-12-25T00:00:00",
        }
    )
    assert info.timezone == "Europe/Stockholm"
    assert info.tariff_data_last_updated == datetime(2026, 1, 2)
