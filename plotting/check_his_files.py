#!/usr/bin/env python
"""
Quick look at a ROMS history file: is it healthy, and how does it compare with
the initial condition (IC) and the open-boundary file (BC)?

Reads one record at a time (the file is ~2.7 GB), writes 3 PNGs and prints a summary.

Usage (run on a compute node, or a login node with a small job, not in a big notebook):
    python check_his_files.py HIS.nc IC.nc BC.nc GRID.nc OUTDIR
"""
import os
import sys
from datetime import datetime, timedelta

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import netCDF4 as nc

BIG = 1.0e30   # anything larger is a fill value

# Reference date for time variables whose units have NO "since <date>" part
# (e.g. the IC/BC files, where units are just "days"). Those values are then
# days since the model reference time. This should match PFM['modtime0'].
MODEL_REF = datetime(1999, 1, 1)


def arr(x):
    """masked or plain array -> float array with NaN for missing/fill."""
    a = np.array(np.ma.filled(x, np.nan), dtype='f8')
    a[np.abs(a) > BIG] = np.nan
    return a


def to_days(values, units):
    """time values + units -> days since 1999-01-01.

    units may be 'X since YYYY-MM-DD hh:mm:ss' or just 'X' (days, seconds, ...),
    in which case the values are relative to MODEL_REF.
    """
    if isinstance(units, bytes):
        units = units.decode()
    unit, sep, ref = units.strip().partition(' since ')
    unit = unit.strip().lower()
    scale = {'second': 1 / 86400., 'seconds': 1 / 86400., 'sec': 1 / 86400., 's': 1 / 86400.,
             'hour': 1 / 24., 'hours': 1 / 24., 'day': 1., 'days': 1.}.get(unit)
    if scale is None:
        raise ValueError('unknown time unit: ' + units)

    if not sep:
        # no reference date given: assume days (etc.) since the model reference time
        ref_dt = MODEL_REF
    else:
        ref = ref.strip().replace('T', ' ')
        ref_dt = None
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
            try:
                ref_dt = datetime.strptime(ref.split('.')[0].split(' UTC')[0].strip(), fmt)
                break
            except ValueError:
                continue
        if ref_dt is None:
            raise ValueError('cannot read time units: ' + units)

    off = (ref_dt - datetime(1999, 1, 1)).total_seconds() / 86400.
    return np.asarray(values, dtype='f8') * scale + off


def days_to_str(d):
    return (datetime(1999, 1, 1) + timedelta(days=float(d))).strftime('%Y-%m-%d %H:%M')


def time_of(ds, varname):
    v = ds.variables[varname]
    return to_days(arr(v[:]), v.units)


def bc_time_name(ds, varname):
    """name of the time variable that goes with a boundary variable"""
    v = ds.variables[varname]
    t = getattr(v, 'time', None)
    if isinstance(t, bytes):
        t = t.decode()
    for cand in (t, v.dimensions[0], 'ocean_time', 'bry_time', 'time'):
        if cand in ds.variables:
            return cand
    raise KeyError('no time variable found for %s (dims %s; file variables: %s)'
                   % (varname, v.dimensions, sorted(ds.variables)[:15]))


def main(his_f, ic_f, bc_f, grid_f, outdir):
    os.makedirs(outdir, exist_ok=True)
    his, ic, bc, grd = (nc.Dataset(f) for f in (his_f, ic_f, bc_f, grid_f))

    th = time_of(his, 'ocean_time')
    nrec = len(th)
    mask = arr(grd['mask_rho'][:]) == 1
    maskf = np.where(mask, 1.0, np.nan)
    nz = his.dimensions['s_rho'].size
    print('=' * 70)
    print('history file : %s' % his_f)
    print('records      : %d   %s  ->  %s' % (nrec, days_to_str(th[0]), days_to_str(th[-1])))
    if nrec > 1:
        print('spacing      : %.1f min' % ((th[1] - th[0]) * 1440))
    print('=' * 70)

    # --- IC (top and bottom layers) -------------------------------------------------
    ic_t = {k: arr(ic[k][0]) for k in ('temp', 'salt')}
    ic_time = to_days(arr(ic['ocean_time'][:]), ic['ocean_time'].units)[0]
    print('IC time      : %s   (units: %s)' % (days_to_str(ic_time), ic['ocean_time'].units))

    # --- per-record statistics ------------------------------------------------------
    stat = {k: [] for k in ('t', 'Tmean', 'Smean', 'Tmin', 'Tmax', 'Smin', 'Smax',
                            'zmean', 'zmin', 'zmax', 'spd', 'nbad')}
    first = last = None
    for n in range(nrec):
        T = arr(his['temp'][n]) * maskf
        S = arr(his['salt'][n]) * maskf
        Z = arr(his['zeta'][n]) * maskf
        U = arr(his['u'][n, -1])          # surface u, v (on their own grids)
        V = arr(his['v'][n, -1])
        # speed at rho points, using the mask to ignore land
        u_r = 0.5 * (U[:, :-1] + U[:, 1:])
        v_r = 0.5 * (V[:-1, :] + V[1:, :])
        spd = np.nanmax(np.hypot(u_r[1:-1, :], v_r[:, 1:-1])) if u_r.size and v_r.size else np.nan
        stat['t'].append(th[n])
        stat['Tmean'].append(np.nanmean(T[-1])); stat['Smean'].append(np.nanmean(S[-1]))
        stat['Tmin'].append(np.nanmin(T)); stat['Tmax'].append(np.nanmax(T))
        stat['Smin'].append(np.nanmin(S)); stat['Smax'].append(np.nanmax(S))
        stat['zmean'].append(np.nanmean(Z)); stat['zmin'].append(np.nanmin(Z)); stat['zmax'].append(np.nanmax(Z))
        stat['spd'].append(spd)
        stat['nbad'].append(int((~np.isfinite(T[:, mask])).sum()))
        if n == 0:
            first = (T[-1].copy(), S[-1].copy())
        if n == nrec - 1:
            last = (T[-1].copy(), S[-1].copy())
        print('rec %2d %s  T %6.2f..%6.2f  S %6.2f..%6.2f  zeta %5.2f..%5.2f  max surf speed %5.2f m/s  bad %d'
              % (n, days_to_str(th[n]), stat['Tmin'][-1], stat['Tmax'][-1], stat['Smin'][-1],
                 stat['Smax'][-1], stat['zmin'][-1], stat['zmax'][-1], spd, stat['nbad'][-1]))
    stat = {k: np.array(v) for k, v in stat.items()}
    hrs = (stat['t'] - stat['t'][0]) * 24.0

    # --- figure 1: time series ------------------------------------------------------
    fig, ax = plt.subplots(2, 2, figsize=(11, 7), constrained_layout=True)
    ax[0, 0].plot(hrs, stat['Tmean'], 'o-'); ax[0, 0].set_title('domain-mean surface temperature (C)')
    ax[0, 1].plot(hrs, stat['Smean'], 'o-'); ax[0, 1].set_title('domain-mean surface salinity')
    ax[1, 0].plot(hrs, stat['zmean'], 'o-', label='mean')
    ax[1, 0].fill_between(hrs, stat['zmin'], stat['zmax'], alpha=0.25, label='min..max')
    ax[1, 0].legend(); ax[1, 0].set_title('free surface (m)')
    ax[1, 1].plot(hrs, stat['spd'], 'o-'); ax[1, 1].set_title('max surface speed (m/s)')
    for a in ax.ravel():
        a.set_xlabel('hours since first record'); a.grid(alpha=0.3)
    # IC level for reference
    ax[0, 0].axhline(np.nanmean(ic_t['temp'][-1] * maskf), color='k', ls='--', lw=0.8)
    ax[0, 1].axhline(np.nanmean(ic_t['salt'][-1] * maskf), color='k', ls='--', lw=0.8)
    fig.savefig(os.path.join(outdir, '1_timeseries.png'), dpi=110)

    # --- figure 2: maps, first/last record and change from IC ----------------------
    ic_top = {'temp': ic_t['temp'][-1] * maskf, 'salt': ic_t['salt'][-1] * maskf}
    fig, ax = plt.subplots(2, 3, figsize=(15, 9), constrained_layout=True)
    for row, (name, k, lim) in enumerate((('temperature', 0, 3.0), ('salinity', 1, 0.6))):
        arr_last = last[k]
        ic_ = ic_top['temp' if k == 0 else 'salt']
        im = ax[row, 0].pcolormesh(ic_, cmap='viridis'); ax[row, 0].set_title('IC surface ' + name)
        fig.colorbar(im, ax=ax[row, 0])
        im = ax[row, 1].pcolormesh(arr_last, cmap='viridis',
                                   vmin=np.nanmin(ic_), vmax=np.nanmax(ic_))
        ax[row, 1].set_title('last record surface %s\n(%s)' % (name, days_to_str(th[-1])))
        fig.colorbar(im, ax=ax[row, 1])
        im = ax[row, 2].pcolormesh(arr_last - ic_, cmap='RdBu_r', vmin=-lim, vmax=lim)
        ax[row, 2].set_title('last record minus IC')
        fig.colorbar(im, ax=ax[row, 2])
    fig.savefig(os.path.join(outdir, '2_maps.png'), dpi=100)

    # --- figure 3: model boundary columns vs the BC file ----------------------------
    # read only the boundary slice from the history file (not the whole 3-D record)
    sides = {'west': lambda v, n: v[n, :, :, 0],
             'south': lambda v, n: v[n, :, 0, :],
             'north': lambda v, n: v[n, :, -1, :]}
    msk = {'west': mask[:, 0], 'south': mask[0, :], 'north': mask[-1, :]}
    fig, ax = plt.subplots(2, 3, figsize=(15, 7), constrained_layout=True, squeeze=False)
    print('-' * 70)
    print('boundary columns of the model vs the BC file (mean |model - BC| over wet points)')
    for c, side in enumerate(sides):
        for r, (var, lab) in enumerate((('temp', 'temp (C)'), ('salt', 'salt'))):
            vname = '%s_%s' % (var, side)
            if vname not in bc.variables:
                ax[r, c].set_title(vname + ' not in BC file'); continue
            tb = time_of(bc, bc_time_name(bc, vname))
            B = arr(bc[vname][:])                      # (time, s_rho, points)
            diffs_top, diffs_bot, diffs_all = [], [], []
            for n in range(nrec):
                m = arr(sides[side](his[var], n))      # (s_rho, points)
                # BC at this time (linear in time; clamp at ends)
                if len(tb) < 2:
                    b = B[0]
                else:
                    i1 = int(np.clip(np.searchsorted(tb, th[n]), 1, len(tb) - 1))
                    w = float(np.clip((th[n] - tb[i1 - 1]) / (tb[i1] - tb[i1 - 1]), 0, 1))
                    b = (1 - w) * B[i1 - 1] + w * B[i1]
                if b.shape != m.shape:
                    print('  shape mismatch for', vname, b.shape, m.shape); break
                d = np.abs(m - b)[:, msk[side]]
                diffs_top.append(np.nanmean(d[-1])); diffs_bot.append(np.nanmean(d[0]))
                diffs_all.append(np.nanmean(d))
            if len(diffs_all) == nrec:
                ax[r, c].plot(hrs, diffs_top, 'o-', label='surface')
                ax[r, c].plot(hrs, diffs_bot, 's-', label='bottom')
                ax[r, c].plot(hrs, diffs_all, 'k--', label='all levels')
                ax[r, c].set_title('%s boundary: |model - BC|, %s' % (side, lab))
                ax[r, c].set_xlabel('hours'); ax[r, c].grid(alpha=0.3)
                if r == 0 and c == 0:
                    ax[r, c].legend()
                print('  %-6s %-5s first %.3f  last %.3f  (all levels)' % (side, var, diffs_all[0], diffs_all[-1]))
    fig.savefig(os.path.join(outdir, '3_boundaries_vs_BC.png'), dpi=100)

    # --- sanity: first record vs IC (should be ~0 if the IC was read correctly) ------
    d0 = np.nanmax(np.abs(first[0] - ic_top['temp'])), np.nanmax(np.abs(first[1] - ic_top['salt']))
    print('-' * 70)
    print('first record vs IC, max |difference| at the surface: T %.4f  S %.4f' % d0)
    print('last record  vs IC, mean change at the surface:       T %+.3f  S %+.3f'
          % (np.nanmean(last[0] - ic_top['temp']), np.nanmean(last[1] - ic_top['salt'])))
    print('records with non-finite values:', int((stat['nbad'] > 0).sum()))
    print('PNGs written to', outdir)


if __name__ == '__main__':
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    main(*sys.argv[1:])
