#!/usr/bin/env python3
"""
Tests for robustness and code-quality improvements.

Run with:  pytest test_changes.py -v
"""
import sys
import types
import json
import inspect
import datetime as dt
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError, URLError

import numpy as np
import pandas as pd
import pytest

# ---------------------------------------------------------------------------
# Stub out getgfs so forcingSort can be imported without the real package.
# ---------------------------------------------------------------------------
_getgfs_stub = types.ModuleType('getgfs')
_getgfs_stub.Forecast = MagicMock()
sys.modules.setdefault('getgfs', _getgfs_stub)


# ===========================================================================
# utils.py
# ===========================================================================

class TestGetDist:
    def test_zero_distance(self):
        from utils import getDist
        assert getDist(1.0, 2.0, 1.0, 2.0) == 0.0

    def test_known_345_triangle(self):
        from utils import getDist
        assert getDist(0.0, 0.0, 3.0, 4.0) == pytest.approx(5.0)

    def test_symmetric(self):
        from utils import getDist
        assert getDist(0.0, 0.0, 3.0, 4.0) == getDist(3.0, 4.0, 0.0, 0.0)


class TestFindCellID:
    """findCellID: previously had an uninitialised-variable bug."""

    def _grid(self):
        """Five cells spaced 10 m apart along the x-axis."""
        labels = np.array([1, 2, 3, 4, 5])
        coorx  = np.array([0.0, 10.0, 20.0, 30.0, 40.0])
        coory  = np.array([0.0,  0.0,  0.0,  0.0,  0.0])
        return labels, coorx, coory

    def test_finds_exact_match(self):
        from utils import findCellID
        labels, coorx, coory = self._grid()
        assert findCellID(labels, 20.0, 0.0, coorx, coory) == 3

    def test_finds_nearby_cell(self):
        from utils import findCellID
        labels, coorx, coory = self._grid()
        # Query exactly at cell 3's centre: dist=0 to cell 3, dist=10 to
        # neighbours (10 is NOT < dC=10), so only cell 3 matches.
        assert findCellID(labels, 20.0, 0.0, coorx, coory) == 3

    def test_raises_when_no_cell_in_range(self):
        """Bug fix: previously returned uninitialised cellPos."""
        from utils import findCellID
        labels, coorx, coory = self._grid()
        with pytest.raises(ValueError, match='No cell found'):
            findCellID(labels, 1000.0, 1000.0, coorx, coory)

    def test_raises_message_contains_coordinates(self):
        from utils import findCellID
        labels, coorx, coory = self._grid()
        with pytest.raises(ValueError, match='500.0'):
            findCellID(labels, 500.0, 0.0, coorx, coory)


class TestGetWindAdv:
    """getWindAdv: previously divided by zero when wind was calm."""

    def _cells(self, n=4, bearing=0.0, length=500.0):
        return (
            np.arange(1, n + 1),
            np.full(n, bearing),
            np.full(n, length),
        )

    def test_zero_wind_does_not_crash(self):
        """Bug fix: zero wind caused ZeroDivisionError."""
        from utils import getWindAdv
        labels, bearings, lengths = self._cells()
        flags, speeds = getWindAdv(labels, bearings, lengths,
                                   wind_spd=0.0, wind_dir=180.0)
        assert np.all(speeds == 0.0)
        assert np.all(flags == 0.0)

    def test_output_lengths_match_cell_count(self):
        from utils import getWindAdv
        n = 6
        labels, bearings, lengths = self._cells(n=n)
        flags, speeds = getWindAdv(labels, bearings, lengths,
                                   wind_spd=5.0, wind_dir=90.0)
        assert len(flags) == n
        assert len(speeds) == n

    def test_projected_speeds_non_negative(self):
        from utils import getWindAdv
        labels, bearings, lengths = self._cells(n=4, bearing=45.0)
        flags, speeds = getWindAdv(labels, bearings, lengths,
                                   wind_spd=8.0, wind_dir=135.0)
        assert np.all(speeds >= 0.0)

    def test_flags_are_valid_values(self):
        """Flags must be -1, 0, or +1."""
        from utils import getWindAdv
        labels, bearings, lengths = self._cells(n=5, bearing=0.0)
        flags, _ = getWindAdv(labels, bearings, lengths,
                              wind_spd=6.0, wind_dir=180.0)
        assert set(flags).issubset({-1.0, 0.0, 1.0})


# ===========================================================================
# model.py — constants
# ===========================================================================

class TestModelConstants:
    """Verify magic numbers were extracted as named constants."""

    def test_cell_xsect(self):
        from model import CELL_XSECT
        assert CELL_XSECT == 200

    def test_q_fac(self):
        from model import Q_FAC
        assert Q_FAC == pytest.approx(0.8)

    def test_r_fac(self):
        from model import R_FAC
        assert R_FAC == 5000

    def test_ecoli_river_scale(self):
        from model import ECOLI_RIVER_SCALE
        assert ECOLI_RIVER_SCALE == 250

    def test_createB_uses_cell_xsect_as_default(self):
        """createB's default xsect parameter must equal CELL_XSECT."""
        from model import createB, CELL_XSECT
        sig = inspect.signature(createB)
        assert sig.parameters['xsect'].default == CELL_XSECT


# ===========================================================================
# model.py — matrix construction
# ===========================================================================

class TestCreateA:
    def test_shape(self):
        from model import createA
        n = 5
        A = createA(np.ones(n) * 200.0, np.ones(n), np.ones(n) * 3.0,
                    Cac=0.05, Td=24.0)
        assert A.shape == (n, n)

    def test_diagonal_is_negative(self):
        from model import createA
        n = 4
        A = createA(np.ones(n) * 200.0, np.ones(n), np.ones(n) * 3.0,
                    Cac=0.05, Td=24.0)
        assert np.all(np.diag(A) < 0)


class TestCreateB:
    def test_shape_swd(self):
        from model import createB
        n = 5
        Q = np.zeros(n)
        Q[2] = 2.0
        B = createB(Q, np.ones(n) * 300.0)
        assert B.shape == (n, n)

    def test_zero_flow_gives_zero_B(self):
        from model import createB
        n = 4
        B = createB(np.zeros(n), np.ones(n) * 200.0)
        assert np.all(B == 0.0)


class TestKfUpdate:
    def _setup(self, nb_cells=5, nb_obs=2):
        x_ = np.ones(nb_cells) * 100.0
        ar_obs_cells = np.full(nb_obs, 80.0)
        D = np.zeros((nb_obs, nb_cells))
        for i in range(nb_obs):
            D[i, i] = 1
        P = np.eye(nb_cells) * 1000.0
        Q = np.eye(nb_cells) * 100.0
        R = np.eye(nb_obs) * 5000.0
        return x_, ar_obs_cells, D, P, Q, R

    def test_output_shapes_no_mardon(self):
        from model import kf_update
        x_, obs, D, P, Q, R = self._setup()
        x_upd, P_new, K = kf_update(x_, obs, D, P, Q, R, mardon_iter=False)
        assert x_upd.shape == x_.shape
        assert P_new.shape == P.shape

    def test_mardon_keeps_concentrations_non_negative(self):
        from model import kf_update
        nb_cells = 4
        x_ = np.ones(nb_cells) * 50.0
        obs = np.array([5.0])           # observation much lower than prior
        D = np.zeros((1, nb_cells))
        D[0, 0] = 1
        P = np.eye(nb_cells) * 500.0
        Q = np.eye(nb_cells) * 50.0
        R = np.eye(1) * 5000.0
        x_upd, _, _ = kf_update(x_, obs, D, P, Q, R, mardon_iter=True)
        assert np.all(x_upd >= 0)


# ===========================================================================
# processObs.py — error handling
# ===========================================================================

class TestQueryDBErrors:
    """queryDB now raises RuntimeError on HTTP/URL failures."""

    def test_http_error_raises_runtime_error(self):
        from processObs import queryDB
        err = HTTPError(url='http://test', code=500,
                        msg='Internal Server Error', hdrs={}, fp=None)
        with patch('processObs.urlopen', side_effect=err):
            with pytest.raises(RuntimeError, match='HTTP 500'):
                queryDB(dt.datetime(2024, 1, 1))

    def test_url_error_raises_runtime_error(self):
        from processObs import queryDB
        err = URLError(reason='Connection refused')
        with patch('processObs.urlopen', side_effect=err):
            with pytest.raises(RuntimeError, match='Could not reach'):
                queryDB(dt.datetime(2024, 1, 1))

    def test_timeout_included_in_urlopen_call(self):
        """urlopen must be called with a timeout argument."""
        from processObs import queryDB, _REQUEST_TIMEOUT
        fake_data = [
            {'datetime': '2024-01-01 10:00:00', 'beach': 'ushaka', 'ecoli': 150}
        ]
        mock_resp = MagicMock()
        with patch('processObs.urlopen', return_value=mock_resp) as mock_open, \
             patch('processObs.js.load', return_value=fake_data):
            queryDB(dt.datetime(2024, 1, 1))
        _, call_kwargs = mock_open.call_args
        assert call_kwargs.get('timeout') == _REQUEST_TIMEOUT

    def test_successful_response_returns_dataframe(self):
        from processObs import queryDB
        fake_data = [
            {'datetime': '2024-01-01 10:00:00', 'beach': 'ushaka', 'ecoli': 150},
            {'datetime': '2024-01-02 09:00:00', 'beach': 'south',  'ecoli': 300},
        ]
        mock_resp = MagicMock()
        with patch('processObs.urlopen', return_value=mock_resp), \
             patch('processObs.js.load', return_value=fake_data):
            result = queryDB(dt.datetime(2024, 1, 1))
        assert isinstance(result, pd.DataFrame)
        assert list(result.columns) == ['datetime', 'beach', 'ecoli']
        assert len(result) == 2


# ===========================================================================
# obscape.py — sentinel constants and formatting
# ===========================================================================

class TestObscapeConstants:
    def test_missing_threshold(self):
        from obscape import _MISSING_THRESHOLD
        assert _MISSING_THRESHOLD == -100

    def test_request_timeout(self):
        from obscape import _REQUEST_TIMEOUT
        assert _REQUEST_TIMEOUT == 30

    def test_timeout_passed_to_urlopen(self):
        """Both urlopen calls in getData must use the timeout constant."""
        from obscape import getData, _REQUEST_TIMEOUT
        mock_resp = MagicMock()
        # Provide minimal valid JSON for both endpoints
        wind_data = {'data': []}
        rain_data = {'data': []}

        with patch('obscape.urlopen', return_value=mock_resp) as mock_open, \
             patch('obscape.js.load', side_effect=[wind_data, rain_data]), \
             patch('obscape.format1HRW', return_value=pd.DataFrame(
                 columns=['datetime', 'wind_speed', 'direction'])), \
             patch('obscape.format1HRR', return_value=pd.DataFrame(
                 columns=['datetime', 'rain'])), \
             patch('obscape.pd.DataFrame.merge', return_value=pd.DataFrame()):
            try:
                getData(dt.datetime(2024, 1, 2), dt.datetime(2024, 1, 1))
            except Exception:
                pass  # we only care about the urlopen calls
        for call in mock_open.call_args_list:
            _, kwargs = call
            assert kwargs.get('timeout') == _REQUEST_TIMEOUT


class TestFormat1HRW:
    def _make_df(self):
        times = pd.date_range('2024-01-01', periods=12, freq='5min', tz='UTC')
        return pd.DataFrame({
            'datetime':       times,
            'east_wind':      np.tile([1.0, -1.0], 6),
            'north_wind':     np.tile([1.0,  1.0], 6),
            'wind_speed':     np.ones(12) * 2.0,
            'wind_direction': np.ones(12) * 45.0,
        })

    def test_returns_expected_columns(self):
        from obscape import format1HRW
        result = format1HRW(self._make_df())
        assert set(result.columns) == {'datetime', 'wind_speed', 'direction'}

    def test_output_is_on_the_hour(self):
        from obscape import format1HRW
        result = format1HRW(self._make_df())
        assert all(result['datetime'].dt.minute == 0)

    def test_handles_zero_east_component(self):
        """Bug fix: e==0 (due-north/south wind) previously caused UnboundLocalError."""
        from obscape import format1HRW
        times = pd.date_range('2024-01-01', periods=12, freq='5min', tz='UTC')
        df = pd.DataFrame({
            'datetime':       times,
            'east_wind':      np.zeros(12),    # pure north — e=0
            'north_wind':     np.ones(12),
            'wind_speed':     np.ones(12),
            'wind_direction': np.zeros(12),
        })
        result = format1HRW(df)                # must not raise
        assert not result['direction'].isna().any()


class TestFormat1HRR:
    def _make_df(self):
        times = pd.date_range('2024-01-01', periods=12, freq='5min', tz='UTC')
        return pd.DataFrame({
            'datetime': times,
            'rain':     np.tile([0.5, 0.0], 6),
        })

    def test_returns_expected_columns(self):
        from obscape import format1HRR
        result = format1HRR(self._make_df())
        assert set(result.columns) == {'datetime', 'rain'}

    def test_rain_is_summed_hourly(self):
        from obscape import format1HRR
        result = format1HRR(self._make_df())
        # 12 five-min intervals = 1 hour; 6 of them have 0.5 mm rain
        assert result['rain'].iloc[0] == pytest.approx(6 * 0.5)


# ===========================================================================
# forcingSort.py — GFS step failure fills NaN instead of crashing
# ===========================================================================

class TestGetGfs:
    """get_gfs now reads Open-Meteo JSON (NOMADS/getgfs was shut down)."""

    def _resp(self, n):
        return {'hourly': {
            'time': ['2026-01-01T%02d:00' % h for h in range(n)],
            'wind_speed_10m': [2.0] * (n - 1) + [None],
            'wind_direction_10m': [90.0] * n,
            'precipitation': [None] + [0.5] * (n - 1),
        }}

    def _get(self, n, length):
        from forcingSort import get_gfs
        with patch('forcingSort.urlopen'), \
             patch('forcingSort.js.load', return_value=self._resp(n)):
            return get_gfs(forecast_length=length)

    def test_trims_to_forecast_length(self):
        assert len(self._get(30, 24)) == 24

    def test_output_columns(self):
        df = self._get(4, 4)
        assert {'datetime', 'wind_speed', 'direction', 'rain'} <= set(df.columns)

    def test_nulls_become_nan_wind_and_zero_rain(self):
        df = self._get(4, 4)
        assert np.isnan(df['wind_speed'].iloc[-1])
        assert df['rain'].iloc[0] == 0.0

    def test_client_error_raises_runtime_error(self):
        from forcingSort import get_gfs
        err = HTTPError('u', 400, 'Bad Request', {}, None)
        with patch('forcingSort.urlopen', side_effect=err):
            with pytest.raises(RuntimeError, match='400'):
                get_gfs()


# ===========================================================================
# postTreatment.py — WQ classification thresholds
# ===========================================================================

class TestWQClassification:
    """_replaceitem: thresholds extracted as named constants."""

    @pytest.fixture(autouse=True)
    def _import(self):
        # Access the private function via the module
        import postTreatment
        self.fn = postTreatment._replaceitem
        self.good_t = postTreatment._WQ_GOOD_THRESHOLD
        self.accept_t = postTreatment._WQ_ACCEPT_THRESHOLD

    def test_constants_have_expected_values(self):
        assert self.good_t == 250
        assert self.accept_t == 500

    def test_zero_is_good(self):
        assert self.fn(0) == 'Good'

    def test_just_below_good_threshold(self):
        assert self.fn(249.9) == 'Good'

    def test_at_good_threshold_is_accept(self):
        assert self.fn(250) == 'Accept'

    def test_middle_of_accept_range(self):
        assert self.fn(375) == 'Accept'

    def test_just_below_accept_threshold(self):
        assert self.fn(499.9) == 'Accept'

    def test_at_accept_threshold_is_bad(self):
        assert self.fn(500) == 'Bad'

    def test_well_above_threshold_is_bad(self):
        assert self.fn(10_000) == 'Bad'


# ===========================================================================
# openmeteo.py -- every hour is tagged with its weather source
# ===========================================================================

class TestOpenMeteoSource:
    def test_parse_tags_rows_as_forecast(self):
        from openmeteo import _parse
        df = _parse({'hourly': {'time': ['2026-01-01T00:00', '2026-01-01T01:00'],
                                'wind_speed_10m': [1.0, None],
                                'wind_direction_10m': [10.0, 20.0],
                                'precipitation': [None, 1.0]}})
        assert list(df['source']) == ['forecast', 'forecast']
        assert df['rain'].iloc[0] == 0.0 and df['wind_speed'].iloc[1] == 1.0


# ===========================================================================
# postTreatment.export_json -- the data file the web app reads
# ===========================================================================

class TestExportJson:
    def _export(self, tmp_path, **kw):
        from postTreatment import export_json
        times = pd.date_range('2026-11-30 00:00', periods=48, freq='h',
                              tz='Africa/Johannesburg')
        ecoli = {'point': np.linspace(-5, 900, 48), 'north': np.zeros(48)}
        src = ['observed'] * 30 + ['forecast'] * 18
        path = str(tmp_path / 'data' / 'wq.json')
        out = export_json(path, times, ecoli, src, generated=times[30], **kw)
        return path, out

    def test_file_matches_return_value(self, tmp_path):
        path, out = self._export(tmp_path)
        assert json.load(open(path)) == out

    def test_trims_old_hours_but_keeps_forecast(self, tmp_path):
        _, out = self._export(tmp_path, hours_back=6)
        assert len(out['times']) == 18 + 6
        assert out['times'][0] == '2026-12-01T00:00:00+02:00'
        assert len(out['rating']['point']) == len(out['times']) == len(out['weather'])

    def test_limits_come_from_the_single_definition(self, tmp_path):
        import postTreatment
        _, out = self._export(tmp_path)
        assert out['limits'] == {'good': postTreatment._WQ_GOOD_THRESHOLD,
                                 'acceptable': postTreatment._WQ_ACCEPT_THRESHOLD}

    def test_ratings_only_no_numbers(self, tmp_path):
        _, out = self._export(tmp_path)
        assert 'ecoli' not in out
        assert set(out['rating']['point']) == {'g', 'a', 'p'} and out['rating']['north'] == 'g' * len(out['times'])

    def test_weather_source_and_demo_flag(self, tmp_path):
        _, out = self._export(tmp_path, demo=True)
        assert out['demo'] is True
        assert set(out['weather']) == {'observed', 'forecast'}
        assert out['weather'][-1] == 'forecast'

    def test_region_and_beach_metadata(self, tmp_path):
        from postTreatment import read_beaches, REGION
        _, out = self._export(tmp_path, beaches=[['north', 'North Beach', -29.8, 31.0], ['x', 'X', 0, 0]])
        assert out['region'] == REGION
        assert out['beaches'] == [['north', 'North Beach', -29.8, 31.0], ['point', 'point', None, None]]
        ids = [b[0] for b in read_beaches()]
        assert ids[0] == 'country club' and ids[-1] == 'point' and len(ids) == 6

    def test_no_temp_file_left_behind(self, tmp_path):
        path, _ = self._export(tmp_path)
        assert not (tmp_path / 'data' / 'wq.json.tmp').exists()


class TestNoHardcodedCredentials:
    def test_postTreatment_has_no_password_literal(self):
        import postTreatment
        src = inspect.getsource(postTreatment)
        assert 'justiixl' not in src and 'database_password' not in src


class TestExportRatingsMatchDFFE:
    def test_boundaries(self, tmp_path):
        from postTreatment import export_json
        times = pd.date_range('2026-11-30', periods=5, freq='h', tz='Africa/Johannesburg')
        out = export_json(str(tmp_path / 'w.json'), times, {'p': [-3, 249.9, 250, 499.9, 500]},
                          ['forecast'] * 5, generated=times[0])
        assert out['rating']['p'] == 'ggaap'


# ===========================================================================
# fews.py -- FEWS observed weather merged with Open-Meteo
# ===========================================================================

def _recs(start, minutes, **cols):
    t = pd.date_range(start, periods=len(next(iter(cols.values()))), freq='%dmin' % minutes)
    return [dict(tstr=x.strftime('%Y-%m-%d %H:%M:%S'), **{k: v[i] for k, v in cols.items()})
            for i, x in enumerate(t)]


def _om(n=12, speed=4.0, rain=0.5):
    return pd.DataFrame({'datetime': pd.date_range('2026-11-01', periods=n, freq='h', tz='UTC'),
                         'wind_speed': speed, 'direction': 90.0, 'rain': rain})


class TestFewsWind:
    def test_hourly_mean_speed_and_vector_mean_direction(self):
        import fews
        # 12 five-minute readings after 00:00: half from 350 deg, half from 10 deg -> ~0 deg, not 180
        recs = _recs('2026-11-01 00:05', 5, windSpeed=[2.0] * 12, windDirection=[350.0, 10.0] * 6)
        h = fews.hourlyWind(recs)
        assert list(h.index) == [pd.Timestamp('2026-11-01 01:00', tz='UTC')]  # hour ending 01:00
        assert h.wind_speed.iloc[0] == pytest.approx(2.0)
        assert min(h.direction.iloc[0], 360 - h.direction.iloc[0]) < 1e-6

    def test_missing_values_and_sparse_hours_dropped(self):
        import fews
        recs = _recs('2026-11-01 00:05', 5, windSpeed=[1.0, -9990, -9990] + [-9990] * 9,
                     windDirection=[90.0] * 12)
        assert fews.hourlyWind(recs).empty  # only one valid reading


class TestFewsRain:
    def test_dry_heartbeat_counts_as_observed_zero(self):
        import fews
        recs = _recs('2026-11-01 00:00', 180, precipitation=[0, 0, 0])  # 00:00, 03:00, 06:00
        r = fews.hourlyRain(recs)
        assert len(r) == 6 and r.sum() == 0

    def test_rain_summed_into_hour(self):
        import fews
        recs = _recs('2026-11-01 00:00', 5, precipitation=[0] + [0.2] * 12)  # 00:05..01:00
        r = fews.hourlyRain(recs)
        assert r[pd.Timestamp('2026-11-01 01:00', tz='UTC')] == pytest.approx(2.4)

    def test_long_silence_ending_in_rain_is_a_gap(self):
        import fews
        recs = _recs('2026-11-01 00:00', 600, precipitation=[0, 5.0])  # 10 h apart, rain at end
        assert fews.hourlyRain(recs).empty

    def test_missed_heartbeat_then_zero_is_dry(self):
        import fews
        recs = _recs('2026-11-01 00:00', 360, precipitation=[0, 0])  # 6 h, 0 mm since -> dry
        assert len(fews.hourlyRain(recs)) == 6


class TestFewsRainEdges:
    def _recs(self, pairs):
        return [{'tstr': t, 'precipitation': v} for t, v in pairs]

    def test_lump_after_long_silence_is_a_gap_not_double_counted(self):
        import fews
        r = fews.hourlyRain(self._recs([('2026-11-01 03:00:00', 0), ('2026-11-01 08:10:00', 4.0),
                                        ('2026-11-01 11:00:00', 0)]))
        h = lambda x: pd.Timestamp('2026-11-01 %02d:00' % x, tz='UTC')
        assert all(h(x) not in r.index for x in range(4, 10))   # 03:00-08:10 can't be placed
        assert r[h(10)] == 0 and r[h(11)] == 0

    def test_rain_onset_after_dry_silence_is_kept(self):
        import fews
        pairs = [('2026-11-01 03:00:00', 0)] + [
            ((pd.Timestamp('2026-11-01 08:05') + pd.Timedelta(minutes=5 * i)).strftime('%Y-%m-%d %H:%M:%S'), 0.2)
            for i in range(12)]
        r = fews.hourlyRain(self._recs(pairs))
        assert r[pd.Timestamp('2026-11-01 09:00', tz='UTC')] == pytest.approx(2.4)
        assert r[pd.Timestamp('2026-11-01 05:00', tz='UTC')] == 0


class TestFewsCache:
    def _fake(self, monkeypatch, fail=False):
        import fews
        def get(kind, sid, a, b):
            if fail:
                raise RuntimeError('down')
            t = pd.date_range(a.floor('D'), b.floor('D'), freq='5min', tz='UTC')
            if kind == 'stations':
                return [{'tstr': x.strftime('%Y-%m-%d %H:%M:%S'), 'windSpeed': 1.0, 'windDirection': 90.0} for x in t]
            return [{'tstr': x.strftime('%Y-%m-%d %H:%M:%S'), 'precipitation': 0} for x in t[::36]]
        monkeypatch.setattr(fews, '_get', get)

    def test_cached_used_when_fews_down(self, tmp_path, monkeypatch):
        import fews
        c, end = str(tmp_path / 'c.csv'), pd.Timestamp('2026-11-05 12:00', tz='UTC')
        self._fake(monkeypatch)
        first = fews.getObserved(end - pd.Timedelta(days=3), end, cache=c)
        assert first.index.max() <= end
        self._fake(monkeypatch, fail=True)
        again = fews.getObserved(end - pd.Timedelta(days=3), end, cache=c)
        assert again.wind_speed.notna().sum() == first.wind_speed.notna().sum() > 0

    def test_damaged_cache_ignored(self, tmp_path, monkeypatch):
        import fews
        c = tmp_path / 'c.csv'
        c.write_text('garbage,\n"unterminated')
        self._fake(monkeypatch)
        end = pd.Timestamp('2026-11-05 12:00', tz='UTC')
        assert fews.getObserved(end - pd.Timedelta(days=2), end, cache=str(c)).wind_speed.notna().any()


class TestFewsMerge:
    def _obs(self, speed, rain):
        idx = pd.date_range('2026-11-01', periods=len(speed), freq='h', tz='UTC')
        return pd.DataFrame({'wind_speed': speed, 'direction': [180.0] * len(speed), 'rain': rain}, index=idx)

    def test_observed_used_and_tagged(self):
        import fews
        nan = float('nan')
        m, _ = fews.merge(_om(4), self._obs([1.0, 1.0, nan, 1.0], [0.0, nan, 0.0, 0.0]))
        assert list(m.wind_source[:4]) == ['observed'] * 4          # 1-h gap interpolated
        assert list(m.rain_source[:4]) == ['observed', 'forecast', 'observed', 'observed']
        assert list(m.source[:4]) == ['observed', 'mixed', 'observed', 'observed']
        assert m.rain[1] == 0.5 and m.om_wind_speed[0] == 4.0

    def test_long_wind_gap_uses_open_meteo(self):
        import fews
        nan = float('nan')
        m, _ = fews.merge(_om(8), self._obs([1.0] + [nan] * 5 + [1.0, 1.0], [0.0] * 8))
        assert list(m.wind_source) == ['observed'] + ['forecast'] * 5 + ['observed'] * 2

    def test_forecast_hours_raw_open_meteo_and_ratio_reported_only(self):
        import fews
        n = 100
        obs = self._obs([2.0] * 80, [0.0] * 80)  # 80 observed hours at half of Open-Meteo
        m, k = fews.merge(_om(n, speed=4.0), obs)
        assert k == pytest.approx(0.5)            # reported...
        assert (m.wind_speed[80:] == 4.0).all()  # ...but not applied (not physically meaningful)
        assert (m.source[80:] == 'forecast').all() and (m.om_wind_speed == 4.0).all()

    def test_too_little_overlap_no_ratio(self):
        import fews
        m, k = fews.merge(_om(12), self._obs([2.0] * 5, [0.0] * 5))
        assert k != k and m.wind_speed[11] == 4.0

    def test_fews_down_falls_back_to_open_meteo(self, monkeypatch):
        import fews
        monkeypatch.setattr(fews, 'getObserved', lambda *a: (_ for _ in ()).throw(RuntimeError('down')))
        m, k = fews.getWeather(_om(5), None, None)
        assert (m.source == 'forecast').all() and (m.wind_speed == 4.0).all() and k != k

    def test_key_never_in_url(self, monkeypatch):
        import fews
        seen = {}
        class Resp:
            def read(self): return b'[]'
        def fake(req, timeout):
            seen['url'], seen['auth'] = req.full_url, req.get_header('Authorization')
            return Resp()
        monkeypatch.setenv('ETHEKWINI_FEWS_KEY', 'SECRET')
        monkeypatch.setattr(fews, 'urlopen', fake)
        fews._get('rain', 60, pd.Timestamp('2026-11-01'), pd.Timestamp('2026-11-02'))
        assert 'SECRET' not in seen['url'] and seen['auth'] == 'Bearer SECRET'


# ===========================================================================
# archive.py -- predictions kept for calibration
# ===========================================================================

class TestArchiveMigration:
    def test_old_column_renamed(self, tmp_path):
        import archive, sqlite3
        path = str(tmp_path / 'old.sqlite')
        sqlite3.connect(path).execute('create table runs(run text primary key, wind_scale real)')
        times = pd.date_range('2026-11-30', periods=3, freq='h', tz='Africa/Johannesburg')
        archive.save(times[0], times, {'p': np.ones(3)}, pd.DataFrame(index=range(3)), 0.5, path=path)
        assert sqlite3.connect(path).execute('select wind_ratio from runs').fetchone() == (0.5,)


class TestArchive:
    def test_saves_values_weather_and_ratio(self, tmp_path):
        import archive, sqlite3
        times = pd.date_range('2026-11-30', periods=72, freq='h', tz='Africa/Johannesburg')
        w = pd.DataFrame({'wind_speed': 1.0, 'direction': 90.0, 'rain': 0.0,
                          'wind_source': 'observed', 'rain_source': 'forecast',
                          'om_wind_speed': 2.0, 'om_direction': 80.0, 'om_rain': float('nan')}, index=range(72))
        path = str(tmp_path / 'a.sqlite')
        archive.save(times[48], times, {'point': np.arange(72.0)}, w, 0.5, path=path)
        archive.save(times[49], times, {'point': np.arange(72.0)}, w, 0.5, path=path)  # second run adds
        db = sqlite3.connect(path)
        assert db.execute('select count(*) from forecast').fetchone()[0] == 48 + 47
        assert db.execute('select min(ecoli) from forecast').fetchone()[0] == 24.0
        assert db.execute('select om_rain, wind_source from weather limit 1').fetchone() == (None, 'observed')
        assert db.execute('select wind_ratio from runs').fetchall() == [(0.5,), (0.5,)]
        archive.save(times[50], times, {'point': np.arange(72.0)}, w, float('nan'), path=path)
        assert db.execute('select wind_ratio from runs where run=?', (times[50].isoformat(),)).fetchone() == (None,)
