# Geography data sources and licences

| Dataset | Source | Licence | Notes |
| --- | --- | --- | --- |
| `nigeria_states.geojson` | Natural Earth v5.1.2 Admin-1 States/Provinces | Public domain | 37 Nigerian state/FCT polygons, simplified to 0.003 degrees, names normalized, centroids computed. |
| `west_africa_countries.geojson` | Natural Earth v5.1.2 Admin-0 Countries | Public domain | Regional context geometry for the basemap, simplified to 0.01 degrees. |
| `nigeria_places.json` | NWI curated state capitals + Natural Earth v5.1.2 Populated Places | Public domain + curated data | 37 state capitals with verified coordinates; cities/towns from Natural Earth. Curated corrections: Opobo assigned to Rivers State, Koko assigned to Delta State; Lagos State capital is Ikeja. Population figures are Natural Earth estimates and are not used for forecasting. |

Natural Earth: https://www.naturalearthdata.com/ (terms of use: public domain, no restrictions).

## Known limitations

- Natural Earth populated places are a general reference gazetteer, not an official
  Nigerian settlement register. It is not exhaustive (many towns and all LGAs are
  absent). A licensed, validated LGA/ward boundary dataset is required before LGA
  search or LGA summaries can be enabled.
- Boundary geometries are simplified for web rendering and must not be used for
  surveying, legal or administrative boundary determinations.
- Rebuild with `python scripts/prepare_geography.py` (deterministic, pinned tag).
