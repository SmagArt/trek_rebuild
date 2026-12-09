# -*- coding: utf-8 -*-
"""Дорожка: метры и темп по скоростям ленты, а не по акселерометру часов.

На дорожке GPS нет, и часы считают скорость сглаженной моделью шагомера: на
интервалах она отстаёт на десятки секунд, а метры внутри отсечек врут. Здесь
каждому кругу часов (нажатие кнопки) задаётся скорость ленты, и метры
раскладываются по ней. Пульс, каденс, время и всё остальное — байты часов как есть.

Разгон ленты линейный: по умолчанию 0 -> 10 км/ч за 14 с (замер на SportsArt
6300HR, 13.11.2026), замедление — та же прогрессия. Разгон каждого круга идёт с
его начала от скорости прошлого круга, у первого — от нуля: старт часов жмётся
вместе с кнопкой ленты. Пауза таймера часов — лента стоит.
"""
import re

from . import fit
from .fit import UINT16, UINT32

LAP, RECORD, SESSION, EVENT = 19, 20, 18, 21
DEFAULT_RAMP_S = 14.0            # секунд на 0 -> 10 км/ч


class TreadmillError(ValueError):
    """Текст для человека."""


def parse_speeds(text):
    """'10 13,3 5 13.3' или '10; 13,3; 4:30' -> [км/ч]. Темп м:сс — на километр."""
    out = []
    for tok in re.split(r'[\s;/|]+', (text or '').strip()):
        if not tok:
            continue
        tok = tok.replace(',', '.')
        m = re.fullmatch(r'(\d+):(\d{1,2})(?:/км|/km)?', tok)
        try:
            if m:
                sec = int(m.group(1)) * 60 + int(m.group(2))
                if sec <= 0:
                    raise ValueError
                out.append(3600.0 / sec)
            else:
                v = float(tok)
                if not 0 <= v <= 30:
                    raise ValueError
                out.append(v)
        except ValueError:
            raise TreadmillError(f'«{tok}» — не скорость. Пиши км/ч (13.3) или темп на км (4:30), '
                                 f'через пробел или «;».') from None
    if not out:
        raise TreadmillError('Впиши скорость ленты на каждом круге, км/ч через пробел: 10 13.3 5 13.3')
    return out


def _mmss(s):
    s = int(round(s))
    return f'{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}' if s >= 3600 else f'{s // 60}:{s % 60:02d}'


def _pace(v):
    return _mmss(1000 / v) if v > 0.05 else '—'


def laps_of(f):
    """[(начало, конец)] кругов в секундах FIT, по порядку."""
    out = []
    for m in f.of(LAP):
        st, el, end = m.get(2), m.get(7), m.get(253)
        if st is None:
            continue
        if el is not None:
            end = st + el / 1000.0
        if end is None or end <= st:
            continue
        out.append((st, end, m))
    out.sort(key=lambda x: x[0])
    return out


def _pauses(f):
    """[(с, по)] где таймер часов стоял."""
    out, stop = [], None
    for m in f.of(EVENT):
        if m.get(0) != 0:                 # не таймер
            continue
        t, typ = m.get(253), m.get(1)
        if t is None:
            continue
        if typ in (1, 4) and stop is None:      # stop / stop_all
            stop = t
        elif typ == 0 and stop is not None:      # start
            out.append((stop, t))
            stop = None
    return out


def _profile(laps, speeds, accel, pauses):
    """Посекундная скорость ленты и накопленные метры от начала первого круга."""
    t0, t1 = laps[0][0], laps[-1][1]
    n = int(t1 - t0) + 2
    v = [0.0] * (n + 1)
    cur = 0.0
    for (st, end, _), kmh in zip(laps, speeds):
        tgt = kmh / 3.6
        for k in range(int(round(st - t0)), min(n, int(round(end - t0))) + 1):
            t = t0 + k
            v[k] = cur
            if any(a <= t < b for a, b in pauses):
                cur = 0.0
            elif accel <= 0:
                cur = tgt
            elif cur < tgt:
                cur = min(tgt, cur + accel)
            elif cur > tgt:
                cur = max(tgt, cur - accel)
    d = [0.0] * (n + 1)
    for k in range(1, n + 1):
        d[k] = d[k - 1] + (v[k - 1] + v[k]) / 2      # трапеции по секунде
    return t0, v, d


def _at(arr, t0, t):
    x = t - t0
    if x <= 0:
        return arr[0]
    k = int(x)
    if k + 1 >= len(arr):
        return arr[-1]
    return arr[k] + (arr[k + 1] - arr[k]) * (x - k)


def rebuild(data, speeds, ramp_s=DEFAULT_RAMP_S):
    """FIT с дорожки + скорости по кругам (км/ч) -> (байты FIT, отчёт)."""
    try:
        f = fit.read(data)
    except fit.FitError as e:
        raise TreadmillError(str(e)) from None
    laps = laps_of(f)
    if not laps:
        raise TreadmillError('В файле нет кругов. Нажимай круг на часах при каждой смене скорости ленты.')
    if len(speeds) != len(laps):
        lst = ', '.join(f'{i + 1}) {_mmss(e - s)}' for i, (s, e, _) in enumerate(laps))
        raise TreadmillError(f'В файле {len(laps)} кругов, а скоростей {len(speeds)}. '
                             f'Круги часов: {lst}. Впиши по скорости на каждый.')
    accel = (10 / 3.6) / ramp_s if ramp_s > 0 else 0.0
    pauses = _pauses(f)
    t0, v, d = _profile(laps, speeds, accel, pauses)
    c = f.cache

    old_m = None
    for m in f.of(SESSION):
        old_m = m.get(9)
    for m in f.of(RECORD):
        t = m.get(253)
        if t is None:
            continue
        sp = _at(v, t0, t)
        m.set(5, _at(d, t0, t) * 100, UINT32, c)
        m.set(73, sp * 1000, UINT32, c)
        if m.d.index(6) >= 0:
            m.set(6, sp * 1000, UINT16, c)
        cad = m.get(4)
        if m.d.index(85) >= 0:                    # длина шага, мм ×10 у Zepp — пересчёт от скорости
            m.set(85, (sp * 60 / (2 * cad) * 10000) if cad and sp > 0.3 else None, UINT16, c)

    rows, total, vmax_all = [], 0.0, 0.0
    for (st, end, m), kmh in zip(laps, speeds):
        dist = _at(d, t0, end) - _at(d, t0, st)
        timer = end - st
        vavg = dist / timer if timer > 0 else 0.0
        vmax = max(v[max(0, int(st - t0)):int(end - t0) + 1] or [0.0])
        vmax_all = max(vmax_all, vmax)
        total += dist
        m.set(9, dist * 100, UINT32, c)
        if m.d.index(13) >= 0:
            m.set(13, vavg * 1000, UINT16, c)
        if m.d.index(14) >= 0:
            m.set(14, vmax * 1000, UINT16, c)
        m.set(110, vavg * 1000, UINT32, c)
        m.set(111, vmax * 1000, UINT32, c)
        rows.append({'n': len(rows) + 1, 'time': _mmss(end - st), 'kmh': round(kmh, 2),
                     'm': round(dist), 'pace': _pace(vavg), 'hr': m.get(15)})

    total_timer = 0.0
    for m in f.of(SESSION):
        timer = (m.get(8) or 0) / 1000.0
        total_timer = timer
        vavg = total / timer if timer > 0 else 0.0
        m.set(9, total * 100, UINT32, c)
        for num, val in ((14, vavg), (15, vmax_all)):
            if m.d.index(num) >= 0:
                m.set(num, val * 1000, UINT16, c)
        m.set(124, vavg * 1000, UINT32, c)
        m.set(125, vmax_all * 1000, UINT32, c)
        if m.d.index(6) >= 0 and m.get(5) == 1:
            m.set(6, 1, 0x00, c)                  # sub_sport: treadmill

    out = fit.write(f)
    rep = {
        'ok': True, 'mode': 'treadmill', 'laps_table': rows,
        'watch_km': round(old_m / 100000, 2) if old_m else None,
        'result_km': round(total / 1000, 2),
        'timer': _mmss(total_timer) if total_timer else None,
        'pace': _pace(total / total_timer) if total_timer else '—',
        'ramp_s': ramp_s,
        'notes': ([f'пауза таймера часов: {len(pauses)} — там лента считается стоящей'] if pauses else []),
    }
    return out, rep
