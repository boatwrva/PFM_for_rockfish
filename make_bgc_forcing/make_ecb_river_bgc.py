#!/usr/bin/env python3
"""Add ROMS-ECB river BGC variables (constant summer dry-weather values, Sutula et al. 2021).

The input river file is copied, never modified.

Step 1, find which river each column is (add --grid for lon/lat):
    python add_ecb_river_bgc.py river_in.nc --list [--grid GRID.nc]
Step 2, fill in RIVER_COLUMNS below, then:
    python add_ecb_river_bgc.py river_in.nc river_out.nc --alk VALUE
"""
import argparse
import os
import shutil
import sys

import netCDF4
import numpy as np

# ---------------- EDIT THIS ----------------
# 0-based column numbers of the "river" dimension (see --list). Every column must appear once.
# For a river with no data here, put its columns under the river you want as a stand-in.
RIVER_COLUMNS = {
    "agua_hedionda_lagoon":   [],
    "san_dieguito_river":     [],
    "los_penasquitos_lagoon": [],
    "mission_bay":            [],
    "tecolote_creek":         [],
}
# -------------------------------------------

# Summer dry values as (NH4, NO3+NO2, TN, TOC, number of days).
# Identified from the day counts (1840 + 1812 = 3652). Units: mmol m-3.
SUMMER_DRY = {
    "agua_hedionda_lagoon":   [(16.48, 27.51,  91.08, 72.14, 1840), (26.75, 80.84, 216.49, 72.14, 1812)],
    "san_dieguito_river":     [(11.31, 59.29, 234.05, 72.14, 1840), (24.23, 49.30, 385.63, 72.14, 1812)],
    "los_penasquitos_lagoon": [( 8.89,  7.50,  38.62, 72.14, 1840), (24.29, 66.43, 202.86, 72.14, 1812)],
    "mission_bay":            [(25.00, 33.84, 253.79, 72.14, 3652)],
    "tecolote_creek":         [( 2.72,  4.11,  18.12, 72.14, 1840), (30.00, 95.36, 292.14, 72.14, 1812)],
}

PH = 7.8
# Organic matter partitioning. These are ASSUMPTIONS, not from Sutula: change as needed.
DISSOLVED_FRAC = 0.8    # of ON and TOC; the rest goes to small detritus
SEMILABILE_FRAC = 0.3   # of the dissolved part; the rest is refractory


def o2_saturation(t, s):
    """Garcia & Gordon (1992) solubility at 1 atm, converted to mmol O2 m-3."""
    ts = np.log((298.15 - t) / (273.15 + t))
    a = [5.80818, 3.20684, 4.11890, 4.93845, 1.01567, 1.41575]
    b = [-7.01211e-3, -7.25958e-3, -7.93334e-3, -5.54491e-3]
    lnc = (sum(ai * ts**i for i, ai in enumerate(a))
           + s * sum(bi * ts**i for i, bi in enumerate(b))
           - 1.32412e-7 * s**2)
    rho = 999.0 + 0.77 * s - 0.0049 * (t - 4.0)**2   # approximate, kg m-3
    return np.exp(lnc) * rho / 1000.0


def tic_from_alk(alk, ph, t, s):
    """TIC (mmol m-3) from alkalinity (meq m-3) and pH. Millero (2006) K1, K2; borate ignored."""
    tk = t + 273.15
    rs = np.sqrt(s)
    pk1 = (-126.34048 + 6320.813 / tk + 19.568224 * np.log(tk)
           + 13.4191 * rs + 0.0331 * s - 5.33e-5 * s**2
           + (-530.123 * rs - 6.103 * s) / tk - 2.06950 * rs * np.log(tk))
    pk2 = (-90.18333 + 5143.692 / tk + 14.613358 * np.log(tk)
           + 21.0894 * rs + 0.1248 * s - 3.687e-4 * s**2
           + (-772.483 * rs - 20.051 * s) / tk - 3.3336 * rs * np.log(tk))
    kw = np.exp(148.9802 - 13847.26 / tk - 23.6521 * np.log(tk)
                + (-5.977 + 118.67 / tk + 1.0495 * np.log(tk)) * rs - 0.01615 * s)
    h, k1, k2 = 10.0**-ph, 10.0**-pk1, 10.0**-pk2
    carb_alk = alk - (kw / h - h) * 1.0e6
    return carb_alk * (h * h + k1 * h + k1 * k2) / (k1 * h + 2.0 * k1 * k2)


def concentrations(name):
    rows = np.array(SUMMER_DRY[name])
    nh4, no3, tn, toc = np.average(rows[:, :4], axis=0, weights=rows[:, 4])
    on = tn - nh4 - no3   # NOT the reported 1.21, which does not add up to TN
    d, sl = DISSOLVED_FRAC, SEMILABILE_FRAC
    return {
        "river_NO3": no3, "river_NH4": nh4,
        "river_semilabileDON": on * d * sl, "river_refractoryDON": on * d * (1 - sl),
        "river_semilabileDOC": toc * d * sl, "river_refractoryDOC": toc * d * (1 - sl),
        "river_SDeN": on * (1 - d), "river_SDeC": toc * (1 - d),
        "river_LDeN": 0.0, "river_LDeC": 0.0,
        "river_Phyt": 0.0, "river_Zoop": 0.0, "river_Chlo": 0.0,
    }


def list_columns(path, grid):
    with netCDF4.Dataset(path) as nc:
        x = np.ma.filled(nc["river_Xposition"][:], np.nan)
        e = np.ma.filled(nc["river_Eposition"][:], np.nan)
        d = np.ma.filled(nc["river_direction"][:], np.nan)
        q = np.abs(np.ma.filled(nc["river_transport"][:], np.nan))
        salt = np.ma.filled(nc["river_salt"][:], np.nan)
    g = netCDF4.Dataset(grid) if grid else None
    print("col     Xi    Eta  dir  mean|Q|   max|Q|  mean salt" + ("       lon      lat" if g else ""))
    for i in range(x.size):
        line = (f"{i:3d} {x[i]:6.0f} {e[i]:6.0f} {d[i]:4.0f} {np.nanmean(q[:, i]):8.3f} "
                f"{np.nanmax(q[:, i]):8.2f} {np.nanmean(salt[:, :, i]):10.2f}")
        if g:   # nearest rho point; good to about one grid cell
            j, k = int(e[i]), int(x[i])
            line += f"  {float(g['lon_rho'][j, k]):9.4f} {float(g['lat_rho'][j, k]):8.4f}"
        print(line)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("infile")
    p.add_argument("outfile", nargs="?")
    p.add_argument("--list", action="store_true")
    p.add_argument("--grid")
    p.add_argument("--alk", type=float, help="river alkalinity, meq m-3")
    args = p.parse_args()

    if args.list:
        return list_columns(args.infile, args.grid)
    if not args.outfile or args.alk is None:
        p.error("need an output file and --alk (or use --list)")
    if os.path.exists(args.outfile):
        sys.exit(f"{args.outfile} already exists; not overwriting")

    with netCDF4.Dataset(args.infile) as nc:
        nriv = len(nc.dimensions["river"])
        temp = np.ma.filled(nc["river_temp"][:], np.nan).astype(float)
        salt = np.ma.filled(nc["river_salt"][:], np.nan).astype(float)
    cols = sorted(c for v in RIVER_COLUMNS.values() for c in v)
    if cols != list(range(nriv)):
        sys.exit(f"RIVER_COLUMNS must list each of 0..{nriv - 1} exactly once; got {cols}")
    if not (np.isfinite(temp).all() and np.isfinite(salt).all() and (salt >= 0).all()):
        sys.exit("river_temp / river_salt have missing or negative values")

    fields = {}
    for name, idx in RIVER_COLUMNS.items():
        for var, value in concentrations(name).items():
            fields.setdefault(var, np.zeros(temp.shape))[:, :, idx] = value
    fields["river_Oxyg"] = o2_saturation(temp, salt)
    fields["river_TAlk"] = np.full(temp.shape, args.alk)
    fields["river_TIC"] = tic_from_alk(args.alk, PH, temp, salt)

    units = {"N": "millimole_nitrogen meter-3", "C": "millimole_carbon meter-3"}
    shutil.copyfile(args.infile, args.outfile)
    with netCDF4.Dataset(args.outfile, "a") as nc:
        for var, data in fields.items():
            v = nc[var] if var in nc.variables else nc.createVariable(
                var, "f8", ("river_time", "s_rho", "river"))
            v.long_name = "river runoff " + var[6:]
            if var == "river_Oxyg":
                v.units = "millimole_oxygen meter-3"
            elif var == "river_TAlk":
                v.units = "milliequivalents meter-3"
            elif var == "river_Chlo":
                v.units = "milligrams_chlorophyll meter-3"
            elif var in ("river_Phyt", "river_Zoop") or var.endswith(("N", "NO3", "NH4")):
                v.units = units["N"]
            else:
                v.units = units["C"]
            v.time = "river_time"
            v[:] = data
        nc.history = "add_ecb_river_bgc.py: summer dry BGC added\n" + getattr(nc, "history", "")

    print(f"wrote {args.outfile}\n")
    for name, idx in RIVER_COLUMNS.items():
        if idx:
            print(name, idx)
            print("   " + ", ".join(f"{k[6:]}={v:.2f}" for k, v in concentrations(name).items() if v))
    for var in ("river_Oxyg", "river_TIC"):
        print(f"{var}: {fields[var].min():.1f} to {fields[var].max():.1f}")


if __name__ == "__main__":
    main()