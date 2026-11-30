#!/usr/bin/env python3
"""
Observed weather from eThekwini FEWS, merged with Open-Meteo.

    merge(om, wind, rain) -> the model's hourly weather: FEWS where it has data,
                             Open-Meteo everywhere else (gaps and the forecast).
    getObserved(start, end) -> hourly FEWS wind (uShaka) and rain (Point gauge).

Chosen stations (Justin, 30 Nov 2026):
    wind : uShaka WX (stations/457), on the beachfront, 5-min readings
    rain : Point rain gauge (rain/60), 5-min when raining, a 0 mm record ~3-hourly when dry

Every hour carries wind_source and rain_source ('observed' or 'forecast') and a
combined `source`: 'observed', 'forecast', or 'mixed' (one of each).

Times are UTC throughout. An hourly value labelled t covers (t-1h, t], matching
Open-Meteo's preceding-hour rain.
See docs/FEWS_REPORT.md for what the API provides and why these stations.
"""
import json
import logging
import os
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

API = 'https://data.ethekwinifews.durban/api/v1'
WIND_STATION = ('stations', 457)   # uShaka WX
RAIN_GAUGE = ('rain', 60)          # Point rain gauge
MISSING = -9990
MIN_WIND_READINGS = 3              # valid readings needed for an observed wind hour
RAIN_HEARTBEAT = 3.25              # h: a dry gauge reports every 3 h
RAIN_MAX_DRY_GAP = 24              # h: longest silence accepted as dry (see hourlyRain)
RAIN_ONSET_MM = 0.5                # mm: rain after a silence small enough to place in its own hour
MAX_WIND_GAP = 2                   # hours of missing wind filled by interpolation
MIN_OVERLAP = 72                   # observed hours needed to estimate the wind ratio
CACHE = 'forcing/fews_hourly.csv'


def _get(kind, sid, start, end):
    '''Raw FEWS records for [start, end] (dates, UTC). Needs ETHEKWINI_FEWS_KEY.'''
    key = os.environ.get('ETHEKWINI_FEWS_KEY')
    if not key:
        raise RuntimeError('ETHEKWINI_FEWS_KEY is not set')
    url = '%s/%s/%s/%s/%s' % (API, kind, sid, start.strftime('%Y-%m-%d'), end.strftime('%Y-%m-%d'))
    logger.info('FEWS GET %s', url)  # the key is in a header, never in the URL
    req = Request(url, headers={'Authorization': 'Bearer ' + key, 'Accept': 'application/json'})
    body = urlopen(req, timeout=60).read()
    try:
        recs = json.loads(body)
    except ValueError:
        raise RuntimeError('FEWS returned no JSON (key rejected?) for %s' % url)
    if not isinstance(recs, list):
        raise RuntimeError('FEWS returned %r for %s' % (type(recs).__name__, url))
    return recs


def _frame(recs, cols):
    df = pd.DataFrame(recs, columns=['tstr'] + cols)
    df['t'] = pd.to_datetime(df.pop('tstr'), utc=True)
    df[cols] = df[cols].apply(pd.to_numeric, errors='coerce').mask(lambda x: x <= MISSING)
    return df.sort_values('t')


def hourlyWind(recs):
    '''Hourly wind from 5-min records: mean speed, vector-mean direction.

    Hours with fewer than MIN_WIND_READINGS valid readings are left out.
    Direction is the bearing the wind blows FROM (as the model expects).
    '''
    df = _frame(recs, ['windSpeed', 'windDirection']).dropna()
    df = df[(df.windSpeed >= 0) & (df.windSpeed < 60)]
    if df.empty:
        return pd.DataFrame(columns=['wind_speed', 'direction'])
    rad = np.radians(df.windDirection)
    df = df.assign(u=df.windSpeed * np.sin(rad), v=df.windSpeed * np.cos(rad), n=1)
    h = df.set_index('t').resample('1h', label='right', closed='right').agg(
        {'windSpeed': 'mean', 'u': 'sum', 'v': 'sum', 'n': 'sum'})
    h = h[h.n >= MIN_WIND_READINGS]
    return pd.DataFrame({'wind_speed': h.windSpeed,
                         'direction': np.degrees(np.arctan2(h.u, h.v)) % 360})


def hourlyRain(recs):
    '''Hourly rain (mm) from gauge records, only for hours the gauge covers.

    Each record holds the rain since the previous record. The gauge logs every
    5 min while it rains and sends a 0 mm "heartbeat" about every 3 h when dry
    (sometimes skipping one). Each record's interval (previous record, this record]
    is trusted when it is
      - at most RAIN_HEARTBEAT h long, or
      - up to RAIN_MAX_DRY_GAP h long and the record shows at most RAIN_ONSET_MM:
        a silence was dry, and a first small tip after it (rain starting) is
        placed in the record's own hour.
    A larger amount after a long silence can't be placed in time, so its whole
    interval is a gap (filled from Open-Meteo), as are hours before the first and
    after the last record. An hour is covered only if every record interval
    touching it is trusted, so rain is never counted from both sources.
    '''
    df = _frame(recs, ['precipitation']).dropna()
    if len(df) < 2:
        return pd.Series(dtype=float, name='rain')
    t, p = df.t.reset_index(drop=True), df.precipitation.to_numpy()
    hours = pd.date_range((t.iloc[0] + pd.Timedelta(hours=1)).ceil('1h'), t.iloc[-1].floor('1h'), freq='1h')
    rain = df.set_index('t').precipitation.resample('1h', label='right', closed='right').sum()
    rain = rain.reindex(hours, fill_value=0.0)
    gap = (t.diff() / pd.Timedelta(hours=1)).to_numpy()
    bad = ~((gap <= RAIN_HEARTBEAT) | ((gap <= RAIN_MAX_DRY_GAP) & (p <= RAIN_ONSET_MM)))
    bad[0] = False  # the first record only marks where the data starts
    covered = np.ones(len(hours), bool)
    for i in np.flatnonzero(bad):  # hour h covers (h-1h, h]; it overlaps (t[i-1], t[i]]
        covered &= ~((hours - pd.Timedelta(hours=1) < t[i]) & (hours > t[i - 1]))
    return rain[covered].rename('rain')


def getObserved(start, end, cache=CACHE):
    '''Hourly observed wind_speed, direction, rain (NaN where FEWS has nothing).

    Keeps a small cache of hourly values so each hourly run only downloads the
    last few days rather than 60 days of 5-minute data (~6 MB).
    '''
    utc = lambda x: x.tz_localize('UTC') if x.tz is None else x.tz_convert('UTC')
    start, end = utc(pd.Timestamp(start)), utc(pd.Timestamp(end))
    old = None
    if cache and os.path.exists(cache):
        try:
            old = pd.read_csv(cache, index_col=0)
            old.index = pd.to_datetime(old.index, utc=True)
            old = old[old.index >= start]
        except Exception as exc:  # a damaged cache must not switch FEWS off for good
            logger.warning('Ignoring unreadable FEWS cache %s (%s)', cache, exc)
            old = None
    # Re-fetch the last 2 days: recent hours may have arrived late. The API takes
    # whole dates and starts them at midnight SAST (22:00 UTC the day before),
    # so ask from a day earlier and let new values fill or replace cached ones.
    fetch_from = start if old is None or old.empty else max(start, old.index.max() - pd.Timedelta(days=2))
    # The end date is a SAST date too, so ask to the day after to get the newest hours.
    fetch_from -= pd.Timedelta(days=1)
    try:
        new = hourlyWind(_get(*WIND_STATION, fetch_from, end + pd.Timedelta(days=1))).join(
            hourlyRain(_get(*RAIN_GAUGE, fetch_from, end + pd.Timedelta(days=1))), how='outer')
    except Exception as exc:
        if old is None or old.empty:
            raise
        logger.warning('FEWS download failed (%s); using the cached observations', exc)
        new = old.iloc[:0]
    new.index = pd.DatetimeIndex(new.index)
    obs = new if old is None or old.empty else new.combine_first(old)
    # Hours not yet complete (labelled after `end`) are left for the next run.
    obs = obs[(obs.index >= start) & (obs.index <= end)].sort_index()
    if cache:
        os.makedirs(os.path.dirname(os.path.abspath(cache)), exist_ok=True)
        obs.to_csv(cache + '.tmp')
        os.replace(cache + '.tmp', cache)
    return obs.reindex(columns=['wind_speed', 'direction', 'rain'])


def _shortGaps(s, n):
    '''True for missing values in runs of at most n, with data on both sides.'''
    na = s.isna()
    run = na.groupby((~na).cumsum()).transform('sum')
    return na & (run <= n) & s.ffill().notna() & s.bfill().notna()


def merge(om, obs):
    '''Combine Open-Meteo (`om`, the model's weather frame) with FEWS `obs`.

    om  : DataFrame with datetime (UTC), wind_speed, direction, rain
    obs : DataFrame indexed by UTC hour with wind_speed, direction, rain (NaN = missing)

    Wind gaps of up to MAX_WIND_GAP hours inside observed data are interpolated
    (tagged 'observed': they sit between measurements) so short dropouts don't flip
    the model to Open-Meteo and back. Longer gaps, and all hours after the last
    observation, use Open-Meteo.

    KNOWN ISSUE (flagged by Justin, 30 Nov 2026): uShaka reads about half of
    Open-Meteo's wind speed, so the model's wind jumps when it switches source.
    Scaling Open-Meteo to match is not physically meaningful, so it is NOT done.
    The ratio (mean uShaka / mean Open-Meteo speed over the hours both have, needs
    MIN_OVERLAP hours, else NaN) is only reported and archived, so the problem can
    be tracked until it is resolved properly. The raw Open-Meteo values are kept in
    om_wind_speed / om_direction / om_rain for checking and calibration.
    Returns (weather frame, wind_ratio).
    '''
    out = om.copy().set_index('datetime')
    obs = obs.reindex(index=out.index, columns=['wind_speed', 'direction', 'rain'])
    # Fill short wind gaps (speed linearly; direction via its vector parts).
    fill = _shortGaps(obs.wind_speed, MAX_WIND_GAP)
    keep = obs.wind_speed.notna() | fill
    rad = np.radians(obs.direction)
    u = (obs.wind_speed * np.sin(rad)).interpolate(limit_area='inside')
    v = (obs.wind_speed * np.cos(rad)).interpolate(limit_area='inside')
    spd = obs.wind_speed.interpolate(limit_area='inside').where(keep)
    dirn = obs.direction.where(obs.direction.notna(), np.degrees(np.arctan2(u, v)) % 360).where(keep)

    w = spd.notna() & dirn.notna()
    r = obs.rain.notna()
    out['om_wind_speed'], out['om_direction'], out['om_rain'] = out.wind_speed, out.direction, out.rain
    out[['wind_speed', 'direction', 'rain']] = out[['wind_speed', 'direction', 'rain']].astype(float)
    both = w & out.wind_speed.notna()
    ratio = float(spd[both].mean() / out.wind_speed[both].mean()) if both.sum() >= MIN_OVERLAP else float('nan')
    out.loc[w, 'wind_speed'] = spd[w]
    out.loc[w, 'direction'] = dirn[w]
    out.loc[r, 'rain'] = obs.rain[r]
    out['wind_source'] = np.where(w, 'observed', 'forecast')
    out['rain_source'] = np.where(r, 'observed', 'forecast')
    out['source'] = np.where(w & r, 'observed', np.where(w | r, 'mixed', 'forecast'))
    logger.info('Weather: %d h observed, %d h mixed, %d h forecast (wind obs %d h, rain obs %d h); '
                'uShaka/Open-Meteo wind ratio %.2f (not applied)', (out.source == 'observed').sum(),
                (out.source == 'mixed').sum(), (out.source == 'forecast').sum(), w.sum(), r.sum(), ratio)
    return out.reset_index(), ratio


def getWeather(om, start, end):
    '''FEWS-first weather; if FEWS fails entirely, Open-Meteo alone (logged).
    Returns (weather frame, wind_ratio).'''
    try:
        obs = getObserved(start, end)
    except Exception as exc:  # network, auth, bad data: never stop the model run
        logger.warning('FEWS unavailable (%s); using Open-Meteo for every hour', exc)
        obs = pd.DataFrame(columns=['wind_speed', 'direction', 'rain'], dtype=float)
    return merge(om, obs)
