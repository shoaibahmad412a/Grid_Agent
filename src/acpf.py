"""AC feasibility check of a DC dispatch (Step 9).

The study plans and grades dispatches with a lossless DC model. This module
asks the next question an operator would ask: does that dispatch also work
on the full AC network? It runs a Newton-Raphson AC power flow (pandapower)
with the dispatch fixed at every generator except the slack, which picks up
the losses and any mismatch, and checks the result against the case limits.

Conventions
- Networks are built from the same MATPOWER file as the DC model
  (pandapower's from_mpc). Operator ids map by file row: branch Lk is row k
  of the branch table, generator Gk row k of the gen table, bus numbers are
  the file's. pandapower's own lookups map rows to its line / trafo /
  impedance / gen / ext_grid elements.
- The edited Network (after apply_edits) gives status, ratings and loads.
  A changed load keeps its power factor: Q scales with P.
- Units: MW, Mvar, MVA, p.u. Branch loading is max(|S_from|, |S_to|) / RATE_A
  in MVA, as MATPOWER defines it.
- Limits: bus voltage within the file's VMIN..VMAX (pglib: 0.94-1.06 p.u.),
  branch loading <= 100 %, slack generator within Pmin..Pmax.
  Generator reactive limits are reported separately (ac_q_ok), because a
  plain power flow does not enforce them.
- Tolerances: 1e-3 p.u. on voltage, 0.1 % on loading, 1e-3 MW on slack P.
"""
from __future__ import annotations

import copy
import warnings
from functools import lru_cache

import numpy as np

from src.dcpf import slack_gen
from src.network import Network

V_TOL = 1e-3          # p.u.
LOADING_TOL = 0.1     # percentage points
P_TOL = 1e-3          # MW
MARGIN_PCT = 5.0      # "near feasible": loading <= 105 % and voltage within +-0.01 p.u. of the limits


@lru_cache(maxsize=4)
def _base(case_path: str):
    """pandapower network of the case file, as converted once (copied before every use)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from pandapower.converter.matpower import from_mpc
        net = from_mpc(str(case_path), f_hz=60)
    net.load = net.load.copy()
    return net


def _branch_flow_mva(pp_net, etype: str, element: int) -> tuple[float, float]:
    """(|S_from|, |S_to|) of one in-service branch in MVA."""
    if etype == "line":
        r = pp_net.res_line.loc[element]
        return float(np.hypot(r.p_from_mw, r.q_from_mvar)), float(np.hypot(r.p_to_mw, r.q_to_mvar))
    if etype == "trafo":
        r = pp_net.res_trafo.loc[element]
        return float(np.hypot(r.p_hv_mw, r.q_hv_mvar)), float(np.hypot(r.p_lv_mw, r.q_lv_mvar))
    r = pp_net.res_impedance.loc[element]
    return float(np.hypot(r.p_from_mw, r.q_from_mvar)), float(np.hypot(r.p_to_mw, r.q_to_mvar))


def _table(etype: str) -> str:
    return {"line": "line", "trafo": "trafo", "impedance": "impedance"}[etype]


def ac_check(case_path: str, net: Network, pg: dict[str, float]) -> dict:
    """AC power flow of dispatch pg (MW per operator gen id) on the edited network `net`.

    Returns ac_status ('ok' | 'diverged' | 'error'), ac_converged, ac_feasible,
    ac_near_feasible, ac_q_ok, ac_vmin_pu, ac_vmax_pu, ac_v_violations (bus numbers),
    ac_max_loading_pct, ac_overloads (branch ids above the limit), ac_slack_gen,
    ac_slack_p_mw, ac_slack_ok, ac_losses_mw, ac_q_violations (gen ids).
    """
    import pandapower as pp

    base = _base(str(case_path))
    p = copy.deepcopy(base)
    look_b = base._from_ppc_lookups["branch"]
    look_g = base._from_ppc_lookups["gen"]

    # branches: status (ratings are checked below from net.rate_a)
    for k in range(net.n_branch):
        etype, el = look_b.element_type.iloc[k], int(look_b.element.iloc[k])
        getattr(p, _table(etype)).loc[el, "in_service"] = bool(net.br_status[k])

    # loads: P from the edited network, Q scaled to keep the power factor
    p0 = base.load.groupby("bus").p_mw.sum()
    q0 = base.load.groupby("bus").q_mvar.sum()
    p.load = p.load.iloc[0:0]
    for i in range(net.n_bus):
        pd_new = float(net.pd[i])
        if pd_new == 0:
            continue
        old_p, old_q = float(p0.get(i, 0.0)), float(q0.get(i, 0.0))
        q_new = old_q * pd_new / old_p if old_p else 0.0
        pp.create_load(p, bus=i, p_mw=pd_new, q_mvar=q_new)

    # generators: fixed P, except the slack (same choice as the DC power flow)
    sk = slack_gen(net)
    for k, gid in enumerate(net.gen_ids):
        etype, el = look_g.element_type.iloc[k], int(look_g.element.iloc[k])
        on = bool(net.gen_status[k])
        if etype == "ext_grid":
            p.ext_grid.loc[el, "in_service"] = on and k == sk
            if on and k != sk:       # the reference unit is not the slack: run it as a PV unit
                vm = float(p.ext_grid.loc[el, "vm_pu"])
                pp.create_gen(p, bus=int(p.ext_grid.loc[el, "bus"]), p_mw=float(pg.get(gid, 0.0)), vm_pu=vm,
                              name=f"ref-{gid}")
            continue
        p.gen.loc[el, "in_service"] = on
        p.gen.loc[el, "p_mw"] = float(pg.get(gid, 0.0)) if on else 0.0
        p.gen.loc[el, "slack"] = on and k == sk
    if sk is not None and look_g.element_type.iloc[sk] == "gen":
        p.gen.loc[int(look_g.element.iloc[sk]), "slack"] = True

    out = {"ac_status": "error", "ac_converged": False, "ac_feasible": False, "ac_near_feasible": False,
           "ac_q_ok": None, "ac_vmin_pu": None, "ac_vmax_pu": None, "ac_v_violations": [],
           "ac_max_loading_pct": None, "ac_overloads": [], "ac_slack_gen": net.gen_ids[sk] if sk is not None else None,
           "ac_slack_p_mw": None, "ac_slack_ok": None, "ac_losses_mw": None, "ac_q_violations": []}
    if sk is None:
        return out
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            pp.runpp(p, numba=False, max_iteration=30)
    except Exception as exc:  # pandapower raises LoadflowNotConverged and others
        out["ac_status"] = "diverged" if "converge" in type(exc).__name__.lower() or "converge" in str(exc).lower() \
            else "error"
        out["ac_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        return out

    out["ac_status"], out["ac_converged"] = "ok", True
    vm = p.res_bus.vm_pu.to_numpy()
    vmin, vmax = p.bus.min_vm_pu.to_numpy(), p.bus.max_vm_pu.to_numpy()
    out["ac_vmin_pu"], out["ac_vmax_pu"] = float(np.nanmin(vm)), float(np.nanmax(vm))
    v_bad = (vm < vmin - V_TOL) | (vm > vmax + V_TOL)
    v_far = (vm < vmin - 0.01) | (vm > vmax + 0.01)
    out["ac_v_violations"] = [int(net.bus_num[i]) for i in np.flatnonzero(v_bad)]

    worst, over, over_margin = 0.0, [], False
    for k, lid in enumerate(net.line_ids):
        if not net.br_status[k] or net.rate_a[k] == 0:
            continue
        etype, el = look_b.element_type.iloc[k], int(look_b.element.iloc[k])
        s = max(_branch_flow_mva(p, etype, el))
        pct = 100.0 * s / float(net.rate_a[k])
        worst = max(worst, pct)
        if pct > 100.0 + LOADING_TOL:
            over.append(lid)
        if pct > 100.0 + MARGIN_PCT:
            over_margin = True
    out["ac_max_loading_pct"], out["ac_overloads"] = worst, over

    # slack output and losses
    etype, el = look_g.element_type.iloc[sk], int(look_g.element.iloc[sk])
    slack_p = float(p.res_ext_grid.loc[el, "p_mw"] if etype == "ext_grid" else p.res_gen.loc[el, "p_mw"])
    out["ac_slack_p_mw"] = slack_p
    out["ac_slack_ok"] = bool(net.pmin[sk] - P_TOL <= slack_p <= net.pmax[sk] + P_TOL)
    gen_p = float(p.res_gen.p_mw[p.gen.in_service].sum()) + float(p.res_ext_grid.p_mw[p.ext_grid.in_service].sum())
    out["ac_losses_mw"] = gen_p - float(p.res_load.p_mw.sum()) - float(p.res_shunt.p_mw.sum() if len(p.shunt) else 0.0)

    # reactive limits (reported, not part of ac_feasible)
    qbad = []
    for k, gid in enumerate(net.gen_ids):
        if not net.gen_status[k]:
            continue
        etype, el = look_g.element_type.iloc[k], int(look_g.element.iloc[k])
        tab, res = (p.ext_grid, p.res_ext_grid) if etype == "ext_grid" else (p.gen, p.res_gen)
        if etype == "ext_grid" and not p.ext_grid.loc[el, "in_service"]:
            continue
        q = float(res.loc[el, "q_mvar"])
        if q < float(tab.loc[el, "min_q_mvar"]) - 1e-3 or q > float(tab.loc[el, "max_q_mvar"]) + 1e-3:
            qbad.append(gid)
    out["ac_q_violations"], out["ac_q_ok"] = qbad, not qbad

    out["ac_feasible"] = bool(not v_bad.any() and not over and out["ac_slack_ok"])
    out["ac_near_feasible"] = bool(not v_far.any() and not over_margin and out["ac_slack_ok"])
    return out
