# eThekwini FEWS weather data: what it provides (checked 30 Nov 2026)

Purpose: decide how to merge FEWS observed weather with Open-Meteo before building it.
**Update (30 Nov 2026): built in `fews.py`** using uShaka WX for wind and the Point gauge for rain
(Justin's choice); see the end of this file.

## Access

- Base: `https://data.ethekwinifews.durban/api/v1/`
- `GET /{type}`: list of stations (public, no key). Types: `stations` (weather),
  `rain`, `storm` (river level), `tide`, `wave`, `cameras`.
- `GET /{type}/{id}`: latest ~24 h (public).
- `GET /{type}/{id}/{YYYY-MM-DD}/{YYYY-MM-DD}`: date range. Needs the header
  `Authorization: Bearer $ETHEKWINI_FEWS_KEY` (other key styles are rejected).
- `docs/api.json` (the schema in CLAUDE.md) needs a browser login, so I worked from the API itself.
- 60 days from one station is ~6 MB of JSON and takes ~5 s.

## Stations near the modelled beachfront (Point to Country Club)

| Station | id | Distance | Data | Interval |
|---|---|---|---|---|
| uShaka WX | 457 | on the beachfront | wind speed/direction, rain, temp, pressure, ... | 5 min |
| City Eng Dept WX | 6447 | ~1.6 km inland | same | 30 min |
| City Eng Dept RAIN | 33 | ~1.6 km | rain only | 5 min when raining, 3-hourly when dry |
| Point RAIN | 60 | ~2.7 km | rain only | as above |
| DBN Point Weather, Point Pump Station | 4123, 6449 | ~2.7 km | no device listed (probably inactive) | - |

## Format

- Time `tstr` is **UTC** (checked against sunshine peak and the requested day boundary).
- `windSpeed` in m/s, `windDirection` in degrees (the direction the wind blows *from*,
  matching the model). Missing values are `-9990`.
- `precipitation` is mm **since the previous record**, so an hourly total is the sum of records.
- History: uShaka goes back at least to Jan 2021 (15-min data then, 5-min now).

## Data quality: last 60 days (1 Oct to 29 Nov 2026), hourly, against Open-Meteo at the same point

| Source | Rain total | Mean wind | Wind correlation with Open-Meteo | Median direction difference | Gaps |
|---|---|---|---|---|---|
| Open-Meteo | 186 mm | 4.1 m/s | - | - | none |
| uShaka WX | **22 mm** | 2.0 m/s | 0.77 | 25° | 13% of hours have no record; 7% of records have no wind |
| City Eng WX | 93 mm | 2.8 m/s | 0.80 | 16° | ~0% |
| City Eng RAIN gauge | 150 mm | - | - | - | dry hours have no record |
| Point RAIN gauge | 183 mm | - | - | - | dry hours have no record |

## What this means (my reading; the decisions are yours)

1. **Rain: use a dedicated rain gauge, not the weather station.** uShaka's weather-station rain
   sensor reads about a tenth of the nearby gauges, so it looks faulty or sheltered. The Point and
   City Eng gauges agree with each other and with Open-Meteo's total.
2. **Wind: FEWS stations read about half of Open-Meteo's wind speed.** This is typical of
   city-sited anemometers that sit below 10 m or are sheltered by buildings. The model's wind
   coefficient (`Cac` = 0.003) was calibrated against one particular source. Feeding it
   wind that is half as strong would roughly halve along-shore transport. This is the biggest
   science decision.
3. **Gaps:** rain gauges send nothing in dry spells, so "no record" has to mean "0 mm" for rain.
   That is indistinguishable from the gauge being offline. Wind gaps are explicit and can fall
   back to Open-Meteo hour by hour.

## Proposed merge (to build once you decide)

For each hour: wind from the chosen FEWS station if it has at least N valid 5-min readings
(vector-averaged), else Open-Meteo; rain from the chosen gauge(s), else Open-Meteo; all forecast
hours from Open-Meteo. Each hour is tagged `observed` or `forecast` (already plumbed through to the
app; wind and rain could be tagged separately if you prefer).

## What was built (30 Nov 2026)

`fews.py`, called from `main.py`:
- **Wind:** uShaka WX (457), hourly mean speed and vector-mean direction from the 5-min readings
  (an hour needs at least 3 valid readings). Gaps of up to 2 h between observations are interpolated.
- **Rain:** Point gauge (60), summed per hour. A silence counts as dry (0 mm, observed) when the
  records either side are at most 3 h 15 min apart, or up to 24 h apart with the later record
  showing 0 mm since the earlier one (a missed heartbeat). Other silences are gaps.
- **Fallback:** Open-Meteo for every other hour and the whole forecast.
- **Wind source jump (KNOWN ISSUE, flagged by Justin):** uShaka reads about half of Open-Meteo's
  wind speed (ratio ~0.48 over 60 days), so the model's wind jumps when an hour switches source.
  Scaling Open-Meteo to match is not physically meaningful, so it is not done; the ratio is logged
  and archived (`runs.wind_ratio`) each run so the issue can be tracked until it is resolved.
- **Labels:** each hour has `wind_source` and `rain_source`; the app shows observed, forecast or
  partly observed. Last live run: 1,101 h observed, 300 h partly observed, 87 h forecast.
- **Cache:** `forcing/fews_hourly.csv`. The API's date ranges start at midnight SAST (22:00 UTC the
  day before), so the cache re-asks from a day earlier.
