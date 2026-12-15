#!/usr/bin/env python3
"""
Summarize NetCDF files so the contents can be pasted/uploaded for review.
Python 3.8 compatible. Needs netCDF4 (or scipy for NetCDF3 files).

    python summarize_nc.py file1.nc [file2.nc ...] > nc_summary.txt

For each file: global attributes, dimensions, and every variable with its
dimensions, shape, units, long_name and min/max/mean (computed on the first
time step, subsampled, so big files stay fast). Time and vertical-coordinate
variables are printed with their first/last values.
"""
import sys
import numpy as np

try:
    from netCDF4 import Dataset
    def attrs(obj):
        return {k: obj.getncattr(k) for k in obj.ncattrs()}
    def opener(p):
        return Dataset(p)
except ImportError:
    from scipy.io import netcdf_file
    def attrs(obj):
        d = {}
        for k, v in vars(obj).items():
            if k.startswith('_') and k != '_FillValue':
                continue
            if k in ('dimensions', 'variables', 'shape', 'dtype', 'maskandscale', 'mmap', 'fp', 'filename', 'version_byte', 'use_mmap', 'mode'):
                continue
            d[k] = v.decode() if isinstance(v, bytes) else v
        return d
    def opener(p):
        return netcdf_file(p, mmap=False)

COORD_HINTS = ('time', 's_rho', 's_w', 'cs_r', 'cs_w', 'theta_s', 'theta_b',
               'hc', 'tcline', 'vtransform', 'vstretching', 'depth', 'lev', 'z_')

def vsize(var):
    return int(np.prod(var.shape)) if len(var.shape) else 1

def dkind(var):
    dt = getattr(var, 'dtype', None)
    if dt is None:
        dt = var.data.dtype
    return np.dtype(dt).kind

def sample(var):
    """first time step (if first dim looks like time), strided in space"""
    dims = var.dimensions
    idx = []
    for i, d in enumerate(dims):
        n = var.shape[i]
        if i == 0 and 'time' in d.lower() and len(dims) > 1:
            idx.append(slice(0, 1))
        elif n > 400:
            idx.append(slice(0, n, max(1, n // 200)))
        else:
            idx.append(slice(None))
    return np.asarray(var[tuple(idx)] if idx else var[:], dtype='f8')

def clean(a, var):
    a = np.ma.masked_invalid(np.ma.masked_values(a, 1e30))
    a = np.ma.masked_greater(a, 1e20)
    for k in ('_FillValue', 'missing_value'):
        v = attrs(var).get(k)
        if v is not None:
            try: a = np.ma.masked_values(a, float(np.ravel(v)[0]))
            except Exception: pass
    return a

for path in sys.argv[1:]:
    ds = opener(path)
    print('=' * 78); print(path); print('=' * 78)
    ga = attrs(ds)
    for k in list(ga)[:15]:
        print('  global %-20s %s' % (k, str(ga[k])[:100]))
    print('  dimensions:', {k: (len(v) if hasattr(v, '__len__') else v) for k, v in ds.dimensions.items()})
    for name, var in ds.variables.items():
        a = attrs(var)
        head = '%-22s dims=%-34s shape=%-22s units=%-12s' % (
            name, str(tuple(var.dimensions)), str(tuple(var.shape)), str(a.get('units', '')))
        try:
            data = var[:] if vsize(var) <= 64 and any(h in name.lower() for h in COORD_HINTS) else None
            if data is not None:
                print(head); print('      values:', np.array2string(np.asarray(data).ravel()[:12], precision=4), '...' if vsize(var) > 12 else '')
            elif dkind(var) in 'fiu' and vsize(var) > 1:
                m = clean(sample(var), var)
                st = '' if m.count() == 0 else 'min=%.4g max=%.4g mean=%.4g' % (m.min(), m.max(), m.mean())
                print(head, st)
            else:
                print(head, '(scalar)' if vsize(var) == 1 else '')
                if vsize(var) == 1:
                    try: val = var[:]
                    except Exception: val = var.getValue()
                    print('      value:', np.asarray(val).ravel())
        except Exception as e:
            print(head, '(could not summarize: %s)' % e)
        ln = a.get('long_name')
        if ln: print('      long_name:', str(ln)[:100])
        if 'calendar' in a: print('      calendar:', a['calendar'])
    ds.close()
