#!/usr/bin/env python3
"""
Keep every run's predictions and weather for future calibration.

The web app only shows ratings (faces); the E. coli values, and the weather
behind them (FEWS and the raw Open-Meteo values side by side), are stored here.
One SQLite file (Python's built-in sqlite3, no server). Each run stores the hours
from `hours_back` before the run to the end of the forecast, so for any hour you
can compare what each run predicted at different lead times with later samples.

    sqlite3 archive/wozolwandle.sqlite \\
      "select run, time, ecoli from forecast where beach='point' order by run, time"

Size: about 500 rows per run for 6 beaches (~4 M rows a year if hourly).
"""
import os
import sqlite3

import numpy as np
import pandas as pd

PATH = os.environ.get('WOZA_ARCHIVE', 'archive/wozolwandle.sqlite')

SCHEMA = '''
-- wind_ratio: mean uShaka / mean Open-Meteo wind speed (diagnostic only, not applied)
create table if not exists runs(run text primary key, wind_ratio real);
create table if not exists forecast(run text, time text, beach text, ecoli real,
    primary key(run, time, beach));
create table if not exists weather(run text, time text,
    wind_speed real, direction real, rain real, wind_source text, rain_source text,
    om_wind_speed real, om_direction real, om_rain real,
    primary key(run, time));
'''
WEATHER = ['wind_speed', 'direction', 'rain', 'wind_source', 'rain_source',
           'om_wind_speed', 'om_direction', 'om_rain']


def save(run, times, ecoli, weather, wind_ratio, path=PATH, hours_back=24):
    '''Store one run.

    run     : tz-aware Timestamp of the run
    times   : tz-aware hourly DatetimeIndex aligned with ecoli and weather rows
    ecoli   : {beach: array of E. coli (CFU/100 mL)}
    weather : DataFrame with the WEATHER columns (missing ones are stored as NULL)
    '''
    times = pd.DatetimeIndex(times)
    keep = np.asarray(times >= run - pd.Timedelta(hours=hours_back))
    t = [x.isoformat() for x in times[keep]]
    r = run.isoformat()
    w = weather.reset_index(drop=True).reindex(columns=WEATHER)[keep]
    w = w.astype(object).where(w.notna(), None)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        # Archives from before 30 Nov 2026 12:00 called this column wind_scale, and in those runs
        # the ratio WAS applied to Open-Meteo wind (scaling was dropped as not physically meaningful).
        if 'wind_scale' in [c[1] for c in db.execute('pragma table_info(runs)')]:
            db.execute('alter table runs rename column wind_scale to wind_ratio')
        db.execute('insert or replace into runs values (?, ?)', (r, None if wind_ratio != wind_ratio else float(wind_ratio)))
        db.executemany('insert or replace into forecast values (?, ?, ?, ?)',
                       [(r, ti, b, float(v)) for b, s in ecoli.items()
                        for ti, v in zip(t, np.asarray(s, float)[keep])])
        db.executemany('insert or replace into weather values (?, ?, %s)' % ', '.join('?' * len(WEATHER)),
                       [(r, ti, *row) for ti, row in zip(t, w.itertuples(index=False))])
