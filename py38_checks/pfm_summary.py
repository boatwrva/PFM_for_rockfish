"""
Drop-in replacement for the big print block in util_functions.py.
Python 3.8 compatible (no nested same-quote f-strings).

Usage in util_functions.py:
    from pfm_summary import print_pfm_summary
    print_pfm_summary(PFM, GI, SS, T1, T4, ocn_ic,
                      steps=[stp1, stp2, stp3, stp4],
                      t_download=dict(atm=t_atm, ocn=t_ocn),
                      t_proc=tproc,                     # was 'tp1' in the processing row
                      t_atm=[tatm1, tatm2, tatm3, tatm4],
                      t_ic=[to1, to2, to3, to4],
                      t_bc=[tb1, tb2, tb3, tb4],
                      t_swan=tsw,
                      t_plot=[tp1, tp2, tp3, tp4],
                      t_roms=[tr1, tr2, tr3, tr4],
                      t_tot=[tot1, tot2, tot3, tot4],
                      t_total=tot_tot)
"""
LEVELS = ('L1', 'L2', 'L3', 'L4')
W = 70
LINE = '-' * W
LW = 14          # label column width
CW = 14          # width of each level column


def _row(label, vals):
    cells = ''.join('{:>{w}}'.format(str(v), w=CW) for v in vals)
    return '{:>{w}}|{}'.format(label, cells, w=LW - 1)


def _blank4(**filled):
    """4 blank cells, with {0: value, ...} filled in."""
    cells = [''] * 4
    for k, v in filled.items():
        cells[int(k)] = v
    return cells


def print_pfm_summary(PFM, GI, SS, T1, T4, ocn_ic, steps, t_download, t_proc,
                      t_atm, t_ic, t_bc, t_swan, t_plot, t_roms, t_tot, t_total):
    t0 = T1['hycom_t0']
    hycom_start = t0[0:4] + '-' + t0[4:6] + '-' + t0[6:] + ' 12:00'
    fmt = "%Y-%m-%d %H:%M"

    print('\n' + LINE)
    print('PFM general information')
    print(LINE)
    print(PFM['start_time'].strftime(fmt), '    :    simulation started [local time]')
    print(PFM['fetch_time'].strftime(fmt), '    :    forecast start time [UTC]')
    print(PFM['fore_end_time'].strftime(fmt), '    :    forecast end time [UTC]')
    print(PFM['forecast_days'], '                 :    forecast length [days]')
    for val, desc in ((PFM['lv4_model'], 'LV4 ocean model'),
                      (PFM['ocn_model'], 'ocean boundary conditions'),
                      (hycom_start, 'hycom forecast start time [UTC]'),
                      (ocn_ic, 'ocean initial condition'),
                      (PFM['atm_model'], 'atmospheric forcing model')):
        print('{:<21}{:<5}{}'.format(str(val), ':', desc))

    print(LINE)
    print(_row('', ['LV1', 'LV2', 'LV3', 'LV4']))
    print(LINE)
    print('{:^{w}}'.format('grid points', w=W))
    print(_row('nx =', [GI[L, 'Lm'] for L in LEVELS]))
    print(_row('ny =', [GI[L, 'Mm'] for L in LEVELS]))
    print(_row('nz =', [SS[L, 'Nz'] for L in LEVELS]))
    print(LINE)
    print('{:^{w}}'.format('time steps', w=W))
    print(_row('', steps))
    print(LINE)
    print('{:^{w}}'.format('parallelization', w=W))
    for lab, key in (('nodes', 'nnodes'), ('Ntilei', 'ntilei'), ('Ntilej', 'ntilej')):
        print(_row(lab, [GI[L, key] for L in LEVELS]))
    if 'swan' in T4:
        print(_row('swan CPUs', ['', '', '', GI['L4', 'np_swan']]))

    print(LINE)
    print('{:^{w}}'.format('timing information for PFM', w=W))
    print('{:^{w}}'.format('[in minutes]', w=W))
    print(LINE)
    print(_row('downloading', ['', '', '', '']))
    print(_row('  atm', [t_download['atm'], '', '', '']))
    print(_row('  ocn', [t_download['ocn'], '', '', '']))
    print(LINE)
    print(_row('processing', [t_proc, '', '', '']))
    print(LINE)
    print(_row('atm', t_atm))
    print(LINE)
    print(_row('ocn ic', t_ic))
    print(LINE)
    print(_row('ocn bc', t_bc))
    print(LINE)
    if 'swan' in T4:
        print(_row('swan files', ['', '', '', t_swan]))
        print(LINE)
    print(_row('plotting', t_plot))
    print(LINE)
    print(_row('ROMS', t_roms))
    print(LINE)
    print(_row('totals', t_tot))
    print(LINE)
    print('{:<{lw}}|{:^{w}}|'.format('TOTAL [min]', t_total, lw=LW - 1, w=CW * 4))
    print(LINE)
    print('\n')
