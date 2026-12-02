# Column names with different units

Some columns have the same name in several tables, but not the same meaning. A query
across tables must convert them first. This page lists the known cases; the crawler
docstrings and the pages of each source say the same.

| Column | Tables | Unit and meaning |
|---|---|---|
| `wind_speed` | `ecmwf.era5`, `ecmwf.era5_eu` | m/s at **100 m** |
| `wind_speed` | `ecmwf.era5_land`, `ecmwf.era5_land_eu` | m/s at **10 m** |
| `wind_speed` | `dwd.cosmo_rea6` | m/s at **10 m** |
| `ghi` | `ecmwf.era5`, `ecmwf.era5_eu`, `ecmwf.era5_land`, `ecmwf.era5_land_eu` | J/m², **energy of the past hour** |
| `ghi` | `dwd.cosmo_rea6` | W/m², **mean power of the past hour** |
| `yahoo_usd_per_barrel` | `opec.opec` | USD per barrel of **WTI** (`CL=F`, front month), not Brent and not the OPEC basket |
| `usd_per_barrel` | `opec.opec` | USD per barrel of the **OPEC basket**, not WTI |

## Converting

- ECMWF `ghi` to the mean power of the hour: `ghi / 3600` gives W/m², the unit of
  `dwd.cosmo_rea6.ghi` (1 h = 3600 s).
- Wind speeds at different heights are not comparable without a conversion. Compare
  the 100 m and the 10 m values only with the height in mind.
