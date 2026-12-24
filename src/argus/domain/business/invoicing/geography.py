"""Project the existing Business directory to the fiscal six-digit catalog."""

from __future__ import annotations

from argus.domain.business.locations import bundled_locations


def fiscal_location(country: str, province: str, municipality: str) -> dict[str, str]:
    directory = bundled_locations()
    # All 32 provinces and 158 municipalities of this snapshot were compared.
    # A new source version needs its own comparison before sending codes.
    if country != "DO" or directory.version != "2019-07":
        return {}
    selected = next((p for p in directory.provinces if p.code == province), None)
    if selected is None:
        return {}
    result = {"province": province.removeprefix("DO-") + "0000"}
    if municipality == "0905" or not any(
        m.code == municipality for m in selected.municipalities
    ):
        # San Víctor is present only as a distrito municipal, not as a municipio.
        return result
    # The catalog lists Municipio Neiba as 030001, not 030100.
    result["municipality"] = "030001" if municipality == "0301" else municipality + "00"
    return result
