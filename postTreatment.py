#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Thu Dec 22 07:53:40 2022

@author: justinpringle

here I do some post work on my results
"""
import json
import os
import numpy as np
import pandas as pd
import configparser
# import utm
# import sqlite3
# from mysql.connector import connection
# import pymysql
import sqlalchemy
# import sys
# sys.path.append('../scripts')
from pretreatment import read_weather
from pretreatment import read_grid
from pretreatment import read_obs_params
import utils as ut
import datetime as dt

def gatherObsFile(ini_file='model_ini.ini'):
    '''
    

    Parameters
    ----------
    ini_file : String, optional
        DESCRIPTION. The default is 'model_ini.ini'.

    Returns
    -------
    obslocs dataframe.

    '''
    #link to ini file
    config = configparser.ConfigParser()
    config.read(ini_file)
    file_obs_locs = config.get('input files','fileObsLocs')
    
    #open obs as df
    df = pd.read_csv(file_obs_locs)
    
    return df

def createSQL_db(obsDF,con):
    '''
    creates an sqlite db

    Parameters
    ----------
    df : TYPE
        DESCRIPTION.

    Returns
    -------
    None.

    '''
    
    #add latlon in degs
    obsDegs = utm.to_latlon(obsDF['X'],obsDF['Y'],36,northern=False)
    
    obsDF['LAT']=obsDegs[0]
    obsDF['LON']=obsDegs[1]
    
    obsDF = obsDF.rename(columns={'name':'beach'})
    
    #get obsCols
    obsCols = obsDF.columns
    
    
    #create a db
    # conn = sqlite3.connect('CWQM.db')
    obsDF.to_sql(name='beachLocs',con=con,if_exists='replace')
    # conn.close()
    # c = conn.cursor()
    #create the beach locs table
    # c.execute('CREATE TABLE IF NOT EXISTS beachLocs \
    #           (id , price number)')

# E. coli thresholds (CFU/100 mL) for beach water quality classification.
# Source: DFFE (2012) South African Water Quality Guidelines for Coastal Marine
# Waters, Vol. 2: Recreational Use, p. ii. The guideline applies them as
# 90th/95th percentiles of a monitoring record; we apply them to the model's
# hourly forecast. THIS IS THE ONLY PLACE THESE NUMBERS LIVE -- the web app
# receives them inside wq.json (see export_json).
_WQ_GOOD_THRESHOLD = 250
_WQ_ACCEPT_THRESHOLD = 500


def _replaceitem(x):
    if x < _WQ_GOOD_THRESHOLD:
        return 'Good'
    elif x < _WQ_ACCEPT_THRESHOLD:
        return 'Accept'
    else:
        return 'Bad'

def create_sql_table_result(res_array,con,ini_file='model_ini.ini',db='WQ'):
    '''
    

    Parameters
    ----------
    res_array : TYPE
        DESCRIPTION.
    con : TYPE
        DESCRIPTION.

    Returns
    -------
    None.

    '''
    
    
    # get observations
    config = configparser.ConfigParser()
    config.read(ini_file)
    file_weather_forcing =  config.get('input files', 'fileWeatherForcing')
    file_grid =  config.get('input files', 'fileGrid')
    file_obs_locs = config.get('input files','fileObsLocs')
    ####################
    #
    ####################
    #get weather data, obs info, grid and create dates
    ar_cell_label, ar_cell_coorx, \
        ar_cell_coory, ar_cell_length, \
        ar_cell_bearing = read_grid(file_grid)
        
    ar_rain, ar_wind_spd, ar_wind_dir = read_weather(file_weather_forcing)
    
    ar_obs_names, ar_obs_coorx, ar_obs_coory = read_obs_params(file_obs_locs)
    
    tab_read_dates = np.genfromtxt(file_weather_forcing, delimiter=',',skip_header=1,
                                   dtype=int)
    ar_dates = tab_read_dates[:,0:4]
    
    #######################
    #create a datetime list
    #######################
    dates = [dt.datetime(yr,mn,dy,hr) for yr,mn,dy,hr in ar_dates]
    
    ######################
    # get length of result
    #####################
    resStop = len(res_array)
    
    emptyD = {'datetime':[],
              'beach':[],
              'wq':[]}
    
    num_obs = len(ar_obs_names)
    
    for i in range(num_obs):
        #get cell id
        cellID_obs = ut.findCellID(ar_cell_label, ar_obs_coorx[i], 
                                   ar_obs_coory[i], ar_cell_coorx, \
                                       ar_cell_coory)-1
        xData = res_array[:,cellID_obs]
        xNew = map(_replaceitem,xData)
        datesData = dates[0:resStop]
        beachData = [ar_obs_names[i] for j in range(resStop)]
        
        emptyD['datetime'].extend(datesData)
        emptyD['beach'].extend(beachData)
        emptyD['wq'].extend(xNew)
        # emptyD['wqV'].extend(xData)
        
    
    df = pd.DataFrame.from_dict(emptyD)
    df['Year'] = df['datetime'].dt.year
    df['Month'] = df['datetime'].dt.month
    df['Day'] = df['datetime'].dt.day
    df['Hour'] = df['datetime'].dt.hour
    df[['beach','wq']] = df[['beach','wq']].values.astype(str)
    
    
    # con_db = con.connect()
    
    df[['datetime','Year','Month','Day','Hour','wq','beach']].to_sql(name=db,con=con,if_exists='replace')
    
    # con_db.close()
    # return df



def create_con(ini_file='db.ini'):
    '''SQLAlchemy engine for the legacy results database.

    Credentials come from db.ini ([database] host/user/password/dbname) --
    never hard-code them here; this repository is public.
    '''
    db = configparser.ConfigParser()
    if not db.read(ini_file):
        raise FileNotFoundError('%s not found -- needed for the SQL push' % ini_file)
    d = db['database']
    url = sqlalchemy.engine.URL.create(
        'mysql+mysqlconnector', username=d['user'].strip(),
        password=d['password'].strip(), host=d['host'].strip(), port=3306,
        database=d['dbname'].strip())
    return sqlalchemy.create_engine(url)


def beach_ecoli(X, ini_file='model_ini.ini'):
    '''Model E. coli series at each beach: {beach_name: X[:, cell]}.'''
    config = configparser.ConfigParser()
    config.read(ini_file)
    labels, cx, cy, _, _ = read_grid(config.get('input files', 'fileGrid'))
    names, ox, oy = read_obs_params(config.get('input files', 'fileObsLocs'))
    return {str(n): X[:, ut.findCellID(labels, x, y, cx, cy) - 1]
            for n, x, y in zip(names, ox, oy)}


_LETTER = {'Good': 'g', 'Accept': 'a', 'Bad': 'p'}


# The region this model covers, and how its beaches appear in the app.
REGION = {'id': 'durban', 'name': 'Durban'}
BEACHES_FILE = 'beaches.csv'   # id (as in obLocs.csv), display name, lat, lon; listed north to south


def read_beaches(path=BEACHES_FILE):
    '''[[id, name, lat, lon], ...] in file order (the order the app lists them).'''
    df = pd.read_csv(path, dtype={'id': str})
    return [[r.id, r.name, float(r.lat), float(r.lon)] for r in df.itertuples()]


def export_json(path, times, ecoli, weather_source, generated, demo=False,
                hours_back=24, region=REGION, beaches=None):
    '''Write the small JSON file the web app reads.

    times          : tz-aware DatetimeIndex (hourly, local time)
    ecoli          : {beach: array of E. coli (CFU/100 mL), aligned with times}
    weather_source : per hour 'observed', 'mixed' or 'forecast'
    generated      : tz-aware Timestamp of the model run
    The app shows ratings only, so each beach is a string with one letter per
    hour: g = Good, a = Acceptable, p = Poor (from _replaceitem, so the limits
    live only above). The E. coli values themselves go to the archive
    (archive.py) for calibration. Keeps only `hours_back` hours before
    `generated` (plus the whole forecast), so the file stays a few kB even for
    many beaches. Written atomically so the web server never serves a
    half-written file.

    One file per region (data/regions/<id>.json); the app reads the list of
    regions from data/regions.json. `beaches` gives names and map positions;
    a modelled beach missing from it is listed under its id without a map pin.
    '''
    times = pd.DatetimeIndex(times)
    keep = times >= generated - pd.Timedelta(hours=hours_back)
    meta = {b[0]: b for b in (beaches or [])}
    order = [b[0] for b in (beaches or []) if b[0] in ecoli] + [b for b in ecoli if b not in meta]
    out = {
        'region': region,
        'beaches': [meta.get(b, [b, b, None, None]) for b in order],
        'generated': generated.isoformat(),
        'demo': demo,
        # The DFFE (2012) limits, for the app's "learn more" text.
        'limits': {'good': _WQ_GOOD_THRESHOLD,
                   'acceptable': _WQ_ACCEPT_THRESHOLD},
        'times': [t.isoformat() for t in times[keep]],
        'weather': list(np.asarray(weather_source)[keep]),
        'rating': {b: ''.join(_LETTER[_replaceitem(v)] for v in np.asarray(s, float)[keep])
                   for b, s in ecoli.items()},
    }
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w') as fh:
        json.dump(out, fh, separators=(',', ':'))
    os.replace(tmp, path)
    return out
