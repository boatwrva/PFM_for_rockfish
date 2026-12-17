#!/usr/bin/env python3
"""
make_ecb_forcing.py
===================
Convert UCLA-ROMS BEC climatology files (60 BEC s-levels, mutiple phyto; 1 zoo; etc groups) into ROMS-ECB tracers on the LV4 grid (15 s-levels) and append them to copies of the existing physics-only IC and BC files.

  IC : BEC full-domain monthly climatology (already on LV4 horizontal grid)
       + physics IC  ->  IC with physics + 18 ECB tracers
  BC : BEC boundary-point DOY climatology (bpt dimension, all four sides)
       + physics BC  ->  BC with physics + 18 ECB tracers (S/N/W, whichever
                         sides exist in the physics BC file)

ECB tracers (ecb_var.h; iCalc = dissolved calcium, iDON_/iDOC_ = semilabile DOM):
  iNO3_ iNH4_ iPO4_ iPhyt iZoop iLDeN iSDeN iChlo iTIC_ iTAlk iLDeC iSDeC
  iOxyg iDON_ iDOC_ irDON irDOC iCalc

NetCDF variable names / time-variable names / units are read from ROMS's
varinfo.yaml (--varinfo) so they match exactly what your executable expects.
If --varinfo is omitted, DEFAULT_NAMES below (GUESSES) are used.

Example
-------
python make_ecb_forcing.py \
  --varinfo /path/to/roms/ROMS/External/varinfo.yaml \
  --phys-ic IC_LV4_LPL_20190601_hplus.nc --bec-ic ic_clim_LV4_06-01.nc \
  --out-ic  IC_LV4_LPL_20190601_ecb.nc \
  --phys-bc BC_LV4_LPL_20192020_hp01.nc  --bec-bc bgc_clim_LV4.nc \
  --out-bc  BC_LV4_LPL_20192020_ecb.nc

Requires: numpy, netCDF4, scipy, pyyaml (only with --varinfo)
"""
import argparse
import datetime as dt
import shutil
import sys

import netCDF4 as nc
import numpy as np
from scipy.ndimage import distance_transform_edt

# =============================================================================
# USER-TUNABLE SETTINGS
# =============================================================================
CN_BEC = 117.0 / 16.0   # C:N (mol/mol) used to convert BEC carbon pools -> N
CN_DET = 106.0 / 16.0   # C:N used for the made-up detritus C from detritus N
                        # (CHECK against the ECB parameter file)

# Theoretical profiles for variables BEC does not provide:
#   v(z, x) = vmin + (v0 - vmin) * exp(-depth/zs) * exp(-dist_to_coast/xs)
# depth in m (positive down), dist in km.  PLACEHOLDER VALUES - replace later.
THEORY = {
    "iSDeN": dict(v0=0.50, vmin=0.01, zs=150.0, xs=30.0),   # mmol N m-3
    "iLDeN": dict(v0=0.10, vmin=0.00, zs=300.0, xs=30.0),   # mmol N m-3
    "irDON": dict(v0=1.00, vmin=1.00, zs=1.0,   xs=1.0),    # constant, mmol N m-3
    "irDOC": dict(v0=6.00, vmin=6.00, zs=1.0,   xs=1.0),    # constant, mmol C m-3
}

# ECB tracer order (index codes) and recipes from BEC variables:
# list of (BEC var, multiplier); summed on the BEC levels before vertical interp.
ECB_ORDER = ["iNO3_", "iNH4_", "iPO4_", "iPhyt", "iZoop", "iLDeN", "iSDeN",
             "iChlo", "iTIC_", "iTAlk", "iLDeC", "iSDeC", "iOxyg", "iDON_",
             "iDOC_", "irDON", "irDOC", "iCalc"]

RECIPES = {
    "iNO3_": [("NO3", 1.0)],
    "iNH4_": [("NH4", 1.0)],
    "iPO4_": [("PO4", 1.0)],
    "iPhyt": [("SPC", 1 / CN_BEC), ("DIATC", 1 / CN_BEC), ("DIAZC", 1 / CN_BEC)],
    "iZoop": [("ZOOC", 1 / CN_BEC)],
    "iChlo": [("SPCHL", 1.0), ("DIATCHL", 1.0), ("DIAZCHL", 1.0)],
    "iTIC_": [("DIC", 1.0)],
    "iTAlk": [("Alk", 1.0)],      # BEC meq m-3 ~ mmol m-3
    "iOxyg": [("O2", 1.0)],
    "iDON_": [("DON", 1.0)],      # ECB iDON_/iDOC_ are SEMILABILE pools == BEC DON/DOC
    "iDOC_": [("DOC", 1.0)],
}   # iCalc = dissolved CALCIUM (varinfo: millimole_calcium meter-3): computed from salinity, see CA_PER_PSU
# Conservative seawater calcium: 10.28 mmol/kg at S=35, times rho ~1025 kg/m3 -> mmol/m3 per psu
CA_PER_PSU = 10.28 * 1025.0 / 35.0      # ~301 mmol m-3 per salinity unit
THEORY_VARS = ["iSDeN", "iLDeN", "iSDeC", "iLDeC", "irDON", "irDOC"]

# GUESSED fallback names - overridden by varinfo.yaml when --varinfo is given.
DEFAULT_NAMES = {
    "iNO3_": "NO3", "iNH4_": "NH4", "iPO4_": "PO4", "iPhyt": "phytoplankton",
    "iZoop": "zooplankton", "iLDeN": "LdetritusN", "iSDeN": "SdetritusN",
    "iChlo": "chlorophyll", "iTIC_": "TIC", "iTAlk": "alkalinity",
    "iLDeC": "LdetritusC", "iSDeC": "SdetritusC", "iOxyg": "oxygen",
    "iDON_": "semilabileDON", "iDOC_": "semilabileDOC", "irDON": "refractoryDON",
    "irDOC": "refractoryDOC", "iCalc": "calcium",
}
SIDE_NAMES = {"s": "south", "n": "north", "w": "west", "e": "east"}


# =============================================================================
# varinfo.yaml handling
# =============================================================================
def load_varinfo(path):
    """index_code -> list of metadata entries (a code can appear more than once)."""
    import yaml
    with open(path) as f:
        # ROMS' own parser accepts 'git_repository: $URL: https://...' but strict YAML does not
        txt = "".join(l for l in f if not l.lstrip().startswith("git_repository"))
    doc = yaml.safe_load(txt)
    out = {}
    for e in doc.get("metadata", []):
        ic = e.get("index_code")
        if ic:
            out.setdefault(str(ic).strip(), []).append(e)
    for ic, lst in out.items():
        if len(lst) > 1 and any(k in ic for k in ECB_ORDER):
            print(f"NOTE varinfo.yaml: {ic} has {len(lst)} entries "
                  f"({', '.join(e['variable'] for e in lst)}) -> data written under ALL of them")
    return out


def state_info(vi, ic):
    """list of (netcdf name, varinfo entry)"""
    lst = vi.get(f"idTvar({ic})") if vi else None
    return [(e["variable"], e) for e in lst] if lst else [(DEFAULT_NAMES[ic], None)]


def bry_info(vi, side, ic):
    """list of (netcdf name, time-variable name, varinfo entry)"""
    lst = vi.get(f"idTbry(i{side},{ic})") if vi else None
    if lst:
        return [(e["variable"], e.get("time", "bio_time"), e) for e in lst]
    return [(f"{DEFAULT_NAMES[ic]}_{side}", "bio_time", None)]


def set_attrs(var, e, ic, time_name):
    var.long_name = (e or {}).get("long_name", ic)
    if e and e.get("units"):
        var.units = e["units"]
    if e and e.get("standard_name"):
        var.standard_name = e["standard_name"]
    var.time = time_name


# =============================================================================
# vertical coordinate + interpolation
# =============================================================================
def zrho(h, hc, sc, Cs, vtransform, zeta=0.0):
    """z at rho points, (K, N), negative downward, index 0 = bottom."""
    h = np.asarray(h, float)[None, :]
    sc = np.asarray(sc, float)[:, None]
    Cs = np.asarray(Cs, float)[:, None]
    if vtransform == 2:
        S = (hc * sc + h * Cs) / (hc + h)
        return zeta + (zeta + h) * S
    z0 = hc * sc + (h - hc) * Cs
    return z0 + zeta * (1.0 + z0 / h)


def vweights(z_src, z_tgt):
    """Linear interpolation weights, clamped (nearest value) outside the source range."""
    Ns, N = z_src.shape
    Nt = z_tgt.shape[0]
    cols = np.arange(N)
    i0 = np.empty((Nt, N), np.int64)
    w = np.empty((Nt, N), np.float64)
    for k in range(Nt):
        idx = (z_src < z_tgt[k][None, :]).sum(axis=0)
        i = np.clip(idx - 1, 0, Ns - 2)
        za, zb = z_src[i, cols], z_src[i + 1, cols]
        dz = zb - za
        ww = np.where(dz > 0, (z_tgt[k] - za) / np.where(dz > 0, dz, 1.0), 0.0)
        i0[k], w[k] = i, np.clip(ww, 0.0, 1.0)
    return i0, w


def vapply(f, i0, w):
    """f (..., Ns, N) -> (..., Nt, N)"""
    idx = np.broadcast_to(i0, f.shape[:-2] + i0.shape)
    a = np.take_along_axis(f, idx, axis=-2)
    b = np.take_along_axis(f, idx + 1, axis=-2)
    return a * (1.0 - w) + b * w


def fill_nan(a, spatial_ndim):
    """Fill NaNs with nearest valid value in the last `spatial_ndim` axes (slice by slice)."""
    if not np.isnan(a).any():
        return a
    out = a.reshape((-1,) + a.shape[-spatial_ndim:]).copy()
    for s in range(out.shape[0]):
        bad = np.isnan(out[s])
        if bad.any() and not bad.all():
            idx = distance_transform_edt(bad, return_distances=False, return_indices=True)
            out[s] = out[s][tuple(idx)]
    return out.reshape(a.shape)


# =============================================================================
# geometry helpers
# =============================================================================
def haversine_km(lon1, lat1, lon2, lat2):
    p = np.pi / 180
    a = (np.sin((lat2 - lat1) * p / 2) ** 2
         + np.cos(lat1 * p) * np.cos(lat2 * p) * np.sin((lon2 - lon1) * p / 2) ** 2)
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


def dist_to_coast_km(mask, lon, lat):
    dx = np.nanmean(haversine_km(lon[:, :-1], lat[:, :-1], lon[:, 1:], lat[:, 1:]))
    dy = np.nanmean(haversine_km(lon[:-1, :], lat[:-1, :], lon[1:, :], lat[1:, :]))
    return distance_transform_edt(mask > 0.5, sampling=(dy, dx))


def theory_field(ic, depth, dist_km):
    """depth (Nt,N) m positive down; dist_km (N,) -> (Nt,N)"""
    if ic == "iSDeC":
        return CN_DET * theory_field("iSDeN", depth, dist_km)
    if ic == "iLDeC":
        return CN_DET * theory_field("iLDeN", depth, dist_km)
    p = THEORY[ic]
    return p["vmin"] + (p["v0"] - p["vmin"]) * np.exp(-depth / p["zs"]) \
        * np.exp(-dist_km[None, :] / p["xs"])


def build_target(ic, get_bec, spatial_ndim, i0, w, depth, dist_km):
    """Returns ECB field on target levels. BEC-derived: (..., Nt, N); theory: (Nt, N)."""
    if ic in THEORY_VARS:
        return theory_field(ic, depth, dist_km)
    acc = None
    for bvar, coef in RECIPES[ic]:
        x = coef * get_bec(bvar)
        acc = x if acc is None else acc + x
    acc = fill_nan(acc, spatial_ndim)
    out = vapply(acc, i0, w)
    n_bad = int(np.isnan(out).sum())
    if n_bad:
        print(f"    WARNING {ic}: {n_bad} NaNs left after fill -> 0")
    return np.clip(np.nan_to_num(out), 0.0, None)   # BEC clim/interp leaves small negatives


# =============================================================================
# IC
# =============================================================================
def make_ic(args, vi):
    print("=== IC ===")
    bec = nc.Dataset(args.bec_ic)
    phys = nc.Dataset(args.phys_ic)
    f = lambda n: np.ma.filled(bec[n][:], np.nan)

    mask = f("mask_rho")
    ne, nx = mask.shape
    assert (ne, nx) == (len(phys.dimensions["eta_rho"]), len(phys.dimensions["xi_rho"])), \
        "BEC IC horizontal grid != physics IC grid"
    N = ne * nx
    wet = mask.ravel() > 0.5
    h_t = np.where(wet & np.isfinite(f("h").ravel()), f("h").ravel(), 10.0)
    hs = f("src_h").ravel()
    h_s = np.where(wet & np.isfinite(hs) & (hs > 0), hs, h_t)

    Cs_s = np.asarray(bec.getncattr("src_Cs_r"), float)
    Ns = len(Cs_s)
    sc_s = (np.arange(Ns) + 0.5) / Ns - 1.0
    z_s = zrho(h_s, float(bec.getncattr("src_hc")), sc_s, Cs_s, args.src_vtransform)
    Cs_t, sc_t = phys["Cs_r"][:], phys["sc_r"][:]
    z_t = zrho(h_t, float(phys["hc"][0]), sc_t, Cs_t, int(phys["Vtransform"][0]))
    i0, w = vweights(z_s, z_t)
    depth = -z_t
    dist = dist_to_coast_km(mask, f("lon_rho"), f("lat_rho")).ravel()

    shutil.copyfile(args.phys_ic, args.out_ic)
    out = nc.Dataset(args.out_ic, "a")
    tdim = "temp_time" if "temp_time" in out.dimensions else "ocean_time"

    def get_bec(v):
        return f(v).astype(np.float32).reshape(Ns, N)

    salt = np.ma.filled(phys["salt"][0], 0.0).reshape(-1, N)
    for ic in ECB_ORDER:
        if ic == "iCalc":
            arr = CA_PER_PSU * salt
        else:
            arr = build_target(ic, get_bec, 1, i0, w, depth, dist)
        arr = np.where(wet[None, :], arr, 0.0).reshape(1, -1, ne, nx).astype(np.float32)
        for name, e in state_info(vi, ic):
            if name in out.variables:
                print(f"  {name} already in file - overwriting")
                v = out[name]
            else:
                v = out.createVariable(name, "f4", (tdim, "s_rho", "eta_rho", "xi_rho"))
                set_attrs(v, e, ic, "ocean_time")
                v.field = f"{name}, scalar, series"
            v[:] = arr
            sel = arr[0][:, wet.reshape(ne, nx)]
            print(f"  {ic:6s} -> {name:16s} min {sel.min():10.3f} max {sel.max():10.3f}")
    out.close()
    print(f"wrote {args.out_ic}")


# =============================================================================
# BC
# =============================================================================
def bry_index(side, blon, blat, lon, lat):
    elon, elat = {"s": (lon[0, :], lat[0, :]), "n": (lon[-1, :], lat[-1, :]),
                  "w": (lon[:, 0], lat[:, 0]), "e": (lon[:, -1], lat[:, -1])}[side]
    d = (blon[:, None] - elon[None, :]) ** 2 + (blat[:, None] - elat[None, :]) ** 2
    j = d.argmin(1)
    err = np.sqrt(d[np.arange(len(j)), j]).max()
    if err > 0.01:
        print(f"  WARNING side {side}: boundary point lon/lat differ from grid by up to {err:.4f} deg")
    return j, elon.size


UNIT_SECONDS = {"s": 1, "sec": 1, "second": 1, "seconds": 1, "min": 60, "minutes": 60,
                "h": 3600, "hr": 3600, "hour": 3600, "hours": 3600, "day": 86400, "days": 86400}


def doy_position(tvals, units, calendar, time_ref):
    """Record times -> fractional day-of-year position. Handles non-CF units such as
    'seconds' / 'days' (no 'since') by using time_ref (ROMS TIME_REF) as the origin."""
    tvals = np.asarray(tvals, float)
    if units is None or "since" not in str(units).lower():
        word = str(units).strip().lower().split()[0] if units else ""
        if word not in UNIT_SECONDS:
            sys.exit(f"Cannot interpret time units {units!r}; pass --time-units "
                     f"'seconds since 1970-01-01' (or similar) matching your TIME_REF.")
        tvals = tvals * UNIT_SECONDS[word]
        units = f"seconds since {time_ref}"
        print(f"  time units {word!r} are not CF: assuming origin {time_ref} (check vs TIME_REF in roms.in)")
    dates = nc.num2date(tvals, units, calendar=calendar,
                        only_use_cftime_datetimes=False, only_use_python_datetimes=True)
    print(f"  BC record times span {dates[0]} -> {dates[-1]}  ({len(dates)} records)")
    pos = []
    for d in dates:
        dd = 28 if (d.month == 2 and d.day == 29) else d.day     # Feb 29 -> Feb 28
        doy0 = (dt.date(2001, d.month, dd) - dt.date(2001, 1, 1)).days
        pos.append(doy0 + (d.hour * 3600 + d.minute * 60 + d.second) / 86400.0)
    return np.array(pos)


def ensure_time(ds, tname, values, src_var):
    if tname in ds.variables:
        assert ds[tname].size == len(values), f"{tname} exists with different length"
        return
    ds.createDimension(tname, len(values))
    v = ds.createVariable(tname, "f8", (tname,))
    for a in ("long_name", "units", "calendar", "field"):
        if a in src_var.ncattrs():
            setattr(v, a, src_var.getncattr(a))
    v[:] = values


def make_bc(args, vi):
    print("=== BC ===")
    bec = nc.Dataset(args.bec_bc)
    phys = nc.Dataset(args.phys_bc)
    grid = nc.Dataset(args.bec_ic)       # only for lon/lat/mask of the LV4 grid
    lon, lat, mask = (np.ma.filled(grid[n][:], np.nan) for n in ("lon_rho", "lat_rho", "mask_rho"))

    letters = np.array([str(s).strip().lower()[0] for s in bec["bpt_side"][:]])
    nb = letters.size
    blon, blat = bec["bpt_lon"][:], bec["bpt_lat"][:]
    dgrid = dist_to_coast_km(mask, lon, lat)
    dist = np.zeros(nb)
    sides = {}
    for L, sname in SIDE_NAMES.items():
        if f"temp_{sname}" not in phys.variables:
            print(f"  side {sname}: not in physics BC file -> skipped")
            continue
        sel = np.where(letters == L)[0]
        j, n_edge = bry_index(L, blon[sel], blat[sel], lon, lat)
        o = np.argsort(j)
        sel, j = sel[o], j[o]
        assert np.array_equal(j, np.arange(n_edge)), \
            f"side {sname}: boundary points do not map 1:1 onto grid edge"
        edge_d = {"s": dgrid[0, :], "n": dgrid[-1, :], "w": dgrid[:, 0], "e": dgrid[:, -1]}[L]
        dist[sel] = edge_d[j]
        sides[sname] = sel

    # vertical weights (per boundary point, using src_h / tgt_h stored in the BEC BC file)
    Cs_s = np.asarray(bec.getncattr("src_Cs_r"), float)
    Ns = len(Cs_s)
    sc_s = (np.arange(Ns) + 0.5) / Ns - 1.0
    h_t = np.ma.filled(bec["tgt_h"][:], np.nan)
    h_s = np.ma.filled(bec["src_h"][:], np.nan)
    h_t = np.where(np.isfinite(h_t) & (h_t > 0), h_t, 10.0)
    h_s = np.where(np.isfinite(h_s) & (h_s > 0), h_s, h_t)
    z_s = zrho(h_s, float(bec.getncattr("src_hc")), sc_s, Cs_s, args.src_vtransform)
    z_t = zrho(h_t, float(phys["hc"][0]), phys["sc_r"][:], phys["Cs_r"][:],
               args.tgt_vtransform)
    i0, w = vweights(z_s, z_t)
    depth = -z_t

    # time mapping: physics-BC record times -> climatological DOY (365, Feb29 -> Feb28)
    tsrc = phys["salt_time"]
    tvals = tsrc[:]
    units = args.time_units or getattr(tsrc, "units", None)
    print(f"  salt_time units attribute: {getattr(tsrc, 'units', None)!r}")
    pos = doy_position(tvals, units, getattr(tsrc, "calendar", "standard"), args.time_ref)
    t0 = np.floor(pos).astype(int) % 365
    t1 = (t0 + 1) % 365
    tw = pos - np.floor(pos)
    doy = bec["doy"][:]
    order_doy = np.argsort(doy)
    assert len(doy) == 365 and np.array_equal(doy[order_doy], np.arange(doy.min(), doy.min() + 365))

    def get_bec(v):
        return np.ma.filled(bec[v][:], np.nan).astype(np.float32)[order_doy]

    def tinterp(daily):
        return ((1 - tw)[:, None, None] * daily[t0] + tw[:, None, None] * daily[t1]).astype(np.float32)

    shutil.copyfile(args.phys_bc, args.out_bc)
    out = nc.Dataset(args.out_bc, "a")

    for ic in ECB_ORDER:
        tgt = None if ic == "iCalc" else build_target(ic, get_bec, 1, i0, w, depth, dist)
        for sname, sel in sides.items():
            edge = "xi_rho" if sname in ("south", "north") else "eta_rho"
            if ic == "iCalc":     # calcium from the physics-BC salinity on this side
                data = (CA_PER_PSU * np.ma.filled(phys[f"salt_{sname}"][:], 0.0)).astype(np.float32)
            else:
                sub = tgt[..., sel]
                if sub.ndim == 2:   # time-independent theory field
                    data = np.broadcast_to(sub.astype(np.float32), (len(tvals),) + sub.shape)
                else:
                    data = tinterp(sub)
            for bname, tname, e in bry_info(vi, sname, ic):
                ensure_time(out, tname, tvals, tsrc)
                if bname in out.variables:
                    v = out[bname]
                else:
                    v = out.createVariable(bname, "f4", (tname, "s_rho", edge))
                    set_attrs(v, e, ic, tname)
                    v.field = f"{bname}, scalar, series"
                v[:] = data
        print(f"  {ic:6s} written for sides {list(sides)}")
    out.close()
    print(f"wrote {args.out_bc}")


# =============================================================================
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--varinfo", help="path to ROMS varinfo.yaml (ECB names/time vars/units)")
    p.add_argument("--phys-ic"); p.add_argument("--bec-ic"); p.add_argument("--out-ic")
    p.add_argument("--phys-bc"); p.add_argument("--bec-bc"); p.add_argument("--out-bc")
    p.add_argument("--time-ref", default="1970-01-01 00:00:00",
                   help="origin date used if the BC time units have no 'since' (match ROMS TIME_REF)")
    p.add_argument("--time-units", help="override BC time units, e.g. 'seconds since 1970-01-01'")
    p.add_argument("--src-vtransform", type=int, default=2, help="BEC Vtransform (default 2)")
    p.add_argument("--tgt-vtransform", type=int, default=2, help="physics BC Vtransform (BC file has none; default 2)")
    a = p.parse_args()

    vi = load_varinfo(a.varinfo) if a.varinfo else None
    if vi is None:
        print("NOTE: no --varinfo given; using GUESSED variable names (DEFAULT_NAMES).")
    else:
        miss = [ic for ic in ECB_ORDER if f"idTvar({ic})" not in vi]
        if miss:
            sys.exit(f"varinfo.yaml has no idTvar entries for {miss} - is this the develop/ECB version?")

    if a.phys_ic and a.bec_ic and a.out_ic:
        make_ic(a, vi)
    if a.phys_bc and a.bec_bc and a.out_bc:
        if not a.bec_ic:
            sys.exit("--bec-ic is also needed for BC (grid lon/lat/mask)")
        make_bc(a, vi)


if __name__ == "__main__":
    main()