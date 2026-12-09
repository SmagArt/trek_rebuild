# -*- coding: utf-8 -*-
"""Дорожка: метры по скоростям ленты с разгоном, по кругам часов."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from trek_rebuild import fit, treadmill  # noqa: E402

SAMPLE = os.path.join(HERE, 'samples', 'garmin-fenix-5-run.fit')


def test_parse():
    assert treadmill.parse_speeds('10 13,3; 5/4:30') == [10, 13.3, 5, 3600 / 270]
    for bad in ('', 'быстро', '45'):
        try:
            treadmill.parse_speeds(bad)
            assert False, bad
        except treadmill.TreadmillError:
            pass


def test_rebuild():
    data = open(SAMPLE, 'rb').read()
    laps = treadmill.laps_of(fit.read(data))
    try:
        treadmill.rebuild(data, [10])
        assert len(laps) == 1
    except treadmill.TreadmillError as e:
        assert f'{len(laps)} кругов' in str(e)
    speeds = [10 + i for i in range(len(laps))]
    out, rep = treadmill.rebuild(data, speeds, ramp_s=0)
    f = fit.read(out)
    assert not f.notes
    for (st, end, _), m, kmh in zip(laps, f.of(19), speeds):
        assert abs(m.get(9) / 100 - kmh / 3.6 * (end - st)) < kmh / 3.6 * 2   # ступенька: метры = v·t
    d = [r.get(5) for r in f.of(20) if r.get(5) is not None]
    assert d == sorted(d)
    assert abs(sum(m.get(9) for m in f.of(19)) / 100000 - rep['result_km']) < 0.01
    # с разгоном метров меньше, чем ступенькой
    _, rep2 = treadmill.rebuild(data, speeds)
    assert rep2['result_km'] < rep['result_km']


if __name__ == '__main__':
    test_parse(); test_rebuild(); print('ok')
