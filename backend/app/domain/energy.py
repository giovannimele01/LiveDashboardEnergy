"""Internal domain codes, independent of any data source.

Sources map their own values to these codes in `ingestion/transforms`.
"""

ZONE_LABELS: dict[str, str] = {
    "NORD": "Nord",
    "CNOR": "Centro-Nord",
    "CSUD": "Centro-Sud",
    "SUD": "Sud",
    "CALA": "Calabria",
    "SICI": "Sicilia",
    "SARD": "Sardegna",
    "ITALIA": "Italia (totale)",
}
TOTAL_ZONE = "ITALIA"

SOURCE_LABELS: dict[str, str] = {
    "THERMAL": "Termoelettrico",
    "HYDRO": "Idroelettrico",
    "WIND": "Eolico",
    "SOLAR": "Fotovoltaico",
    "GEOTHERMAL": "Geotermico",
    "SELF_CONSUMPTION": "Autoconsumo",
}
