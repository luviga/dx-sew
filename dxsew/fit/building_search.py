"""Draws, caps, search and checks of the building choice (decision K111).

Each load shape of a representative feeder has a matched set of buildings (phase 3
of the coupling) and a number of customers. The step gives every customer one
building of the shape's sample of that set, so that the weighted sum of the
representatives' hourly curves follows the area's hourly target on the fit
hours. Method, inputs and outputs: docs/buildings.md. This module holds the
parts that read no file: every value comes in as an argument.

Random draws
------------
shape generator   numpy.random.default_rng([seed, crc32("<representative>|<shape>")]),
                  one per load shape, so a shape's draw does not depend on the
                  order in which shapes are visited.
sample            ``sample_of``: the building of the shape table and a draw
                  without replacement from the other buildings of the matched
                  set, with the sample seed.
order             ``order``: one random order of the shape's sample, with the
                  run's seed.
visit order       numpy.random.default_rng(seed).permutation, once for the order
                  in which the start visits the homes' shapes and once per pass
                  for the order in which the search visits the shapes.

Start (``start_allocation``)
----------------------------
Businesses: the first min(K, customers, sample size) buildings of the shape's
order, the customers spread over them as evenly as whole numbers allow. Homes:
shape after shape in the visit order, each customer goes to the heating class
that is furthest below its reference share of the weighted customers placed so
far (ties to the class listed first), among the classes the shape's sample
holds; the customers of a class are spread over its first buildings of the
order, max(1, round(K x class customers / shape customers)) of them at most.

Search (``search``)
-------------------
m(h) is the weighted sum over shapes of count x building curve, T(h) the target,
both on the fit hours, and the error is sum T^2 - (sum m T)^2 / sum m^2, the
squared error left after the least-squares scale. Shape after shape, the best
move of one customer from a building with a count to another building of the
sample is made when it lowers the error by more than ``minimum_gain`` of sum T^2,
and repeated until no move of the shape helps. A pass visits every shape; the
search stops when a pass makes no move or after ``time_limit_s``.

Limits, checked on every move:
heating     the weighted shares of the heating classes stay within ``tolerance``
            of the reference. A move from class a to class b is allowed when
            (W_a - w) / W >= ref_a - tolerance and (W_b + w) / W <= ref_b + tolerance.
diversity   no building carries more than cap = ceil(share x n) of a shape's n
            customers; a shape whose sample of L buildings cannot meet it takes
            cap = ceil(n / L) (``caps_of``).
Repair: when the start breaks the cap in a shape, customers move one at a time
from the building with the largest count to a building below the cap, of the
same heating class when one is free, else of the free class furthest below its
reference; within the class the one with the lowest error. When the heating
limit blocks every such move, one compensating move is made first in another
shape of homes, into the class that is short, and the repair retries.
"""

from __future__ import annotations

import math
import time
import zlib
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np
import pandas as pd

from dxsew.config import load_units

PERCENT = load_units()["percent_per_unit"]
HOMES = "res"
LIST_COLUMNS = ["representative", "shape", "sector", "bldg_id", "count"]


class ChoiceError(RuntimeError):
    """An input or a result of the building choice breaks one of its rules."""


@dataclass
class Data:
    """Everything the draws, the search and the checks read.

    ``sh``: one row per load shape, sorted by representative and shape, with the
    columns representative, shape, sector, customers, candidates (the matched
    set), subset (the sample), w (the representative's weight) and
    shape_annual_kwh. ``b``: one row per building of the samples (sector,
    bldg_id, annual_meta_kwh, heat_class). ``row``: (sector, bldg_id) to the row
    of ``b`` and of ``hourly``. ``cls``: (sector, bldg_id) to the heating class.
    ``recs``: reference share of each class. ``hourly``: MW of one customer per
    building and hour of ``target``. ``recipe_customers``: customers of each
    representative in its case's recipe.
    """

    sh: pd.DataFrame
    b: pd.DataFrame
    row: dict
    cls: dict
    recs: dict
    classes: tuple
    hourly: np.ndarray
    target: pd.Series
    weights: pd.Series
    recipe_customers: dict = field(default_factory=dict)
    folders: dict = field(default_factory=dict)


def shape_rng(seed: int, representative: str, shape: str) -> np.random.Generator:
    """The generator of one load shape for one seed."""
    return np.random.default_rng([seed, zlib.crc32(f"{representative}|{shape}".encode("utf-8"))])


def sample_of(candidates: list[int], chosen: int, customers: int, minimum: int, seed: int,
              representative: str, shape: str) -> list[int]:
    """The sample of a matched set: ``chosen`` first, then the drawn buildings in rising order.

    Size min(len(candidates), max(minimum, customers)); ``chosen`` is the building
    of the shape table and is always kept.
    """
    size = min(len(candidates), max(minimum, customers))
    others = [b for b in candidates if b != chosen]
    rng = shape_rng(seed, representative, shape)
    pick = list(rng.choice(np.asarray(others, dtype=np.int64), size=max(size - 1, 0), replace=False)) if others else []
    return [int(chosen)] + sorted(int(b) for b in pick)


def spread(buildings: list[int], n: int) -> list[tuple[int, int]]:
    """``n`` customers over ``buildings`` as evenly as whole numbers allow, the first ones taking the rest."""
    k = len(buildings)
    return [(b, n // k + (1 if i < n % k else 0)) for i, b in enumerate(buildings)]


def order(r, seed: int) -> list[int]:
    """One random order of the sample of shape ``r`` (a row of ``Data.sh``) for ``seed``."""
    return [int(x) for x in shape_rng(seed, r.representative, r.shape).permutation(np.asarray(r.subset, dtype=np.int64))]


def first_buildings(d: Data, seed: int, k: int) -> dict:
    """Per shape, its customers spread over the first min(k, customers, sample size) buildings of its order."""
    out = {}
    for r in d.sh.itertuples(index=False):
        o = order(r, seed)
        kk = min(k, r.customers, len(o))
        out[(r.representative, r.shape)] = spread(o[:kk], r.customers)
    return out


def start_allocation(d: Data, seed: int, k: int) -> dict:
    """The start of the search: ``first_buildings`` for businesses, homes drawn by heating class.

    Returns {(representative, shape): [(bldg_id, count), ...]}.
    """
    classes = d.classes
    out = first_buildings(d, seed, k)
    res = list(d.sh[d.sh["sector"] == HOMES].itertuples(index=False))
    visit = np.random.default_rng(seed).permutation(len(res))
    given = {c: 0.0 for c in classes}
    total = 0.0
    for i in visit:
        r = res[i]
        o = order(r, seed)
        by_class = {c: [b for b in o if d.cls[(HOMES, b)] == c] for c in classes}
        avail = [c for c in classes if by_class[c]]
        counts = {c: 0 for c in classes}
        for _ in range(int(r.customers)):
            best = max(avail, key=lambda c: (d.recs[c] * (total + r.w) - given[c], -classes.index(c)))
            counts[best] += 1
            given[best] += r.w
            total += r.w
        rows = []
        for c in classes:
            if counts[c] == 0:
                continue
            nb = min(counts[c], len(by_class[c]), max(1, int(round(k * counts[c] / r.customers))))
            rows += spread(by_class[c][:nb], counts[c])
        out[(r.representative, r.shape)] = rows
    return out


def caps_of(d: Data, share) -> dict:
    """Per shape: (cap, nominal cap ceil(share x n), True when the sample is too small for the nominal cap)."""
    out = {}
    s = Fraction(str(share))
    for r in d.sh.itertuples(index=False):
        n, L = int(r.customers), len(r.subset)
        nominal = math.ceil(s * n)
        floor = math.ceil(Fraction(n, L))
        out[(r.representative, r.shape)] = (max(nominal, floor), nominal, floor > nominal)
    return out


def search(d: Data, start: dict, seed: int, h_fit: np.ndarray, t_fit: np.ndarray, minimum_gain: float,
           time_limit: float, tolerance: float, heat: bool = False, share=None, max_passes: int | None = None,
           log=None) -> tuple[dict, dict]:
    """The search inside the heating and diversity limits.

    ``h_fit`` (buildings x fit hours) and ``t_fit`` (fit hours) are the only data
    it reads about hours. ``heat`` turns the heating limit on, ``share`` is the
    diversity share (None for no cap). Returns the allocation
    {(representative, shape): [(bldg_id, count), ...]} and the run's record, with
    the error of the start (``fit_sse_start``), after the repair and at the end.
    """
    t0 = time.time()
    classes = d.classes
    tt = float(t_fit @ t_fit)
    caps = caps_of(d, share) if share else None
    cidx = {c: i for i, c in enumerate(classes)}
    ref = np.array([float(d.recs[c]) for c in classes])
    tol = float(tolerance)
    W = np.zeros(len(classes))
    shapes = []
    m = np.zeros(h_fit.shape[1])
    for r in d.sh.itertuples(index=False):
        key = (r.representative, r.shape)
        idx = np.array([d.row[(r.sector, b)] for b in r.subset], dtype=np.int64)
        pos = {b: j for j, b in enumerate(r.subset)}
        c = np.zeros(len(idx), dtype=np.int64)
        for b, n in start[key]:
            c[pos[b]] += n
        ci = np.array([cidx[d.cls[(r.sector, b)]] if r.sector == HOMES else -1 for b in r.subset], dtype=np.int64)
        if r.sector == HOMES:
            np.add.at(W, ci, r.w * c)
        shapes.append({"key": key, "w": float(r.w), "idx": idx, "subset": list(r.subset), "c": c, "ci": ci,
                       "res": r.sector == HOMES, "cap": caps[key][0] if caps else None, "gram": None, "g": None})
        m += r.w * (c @ h_fit[idx])
    Wtot = float(W.sum())
    if heat:
        gap0 = np.abs(W / Wtot - ref)
        if (gap0 > tol).any():
            raise ChoiceError(f"the start breaks the heating limit: gaps {gap0}")
    mt, mm = float(m @ t_fit), float(m @ m)
    err = tt - mt * mt / mm

    def masks(s, a_idx):
        """Allowed moves (rows a_idx, every column) under the two limits."""
        ok = np.ones((len(a_idx), len(s["idx"])), dtype=bool)
        if heat and s["res"]:
            w = s["w"]
            down = (W - w) / Wtot >= ref - tol
            up = (W + w) / Wtot <= ref + tol
            ca, cb = s["ci"][a_idx], s["ci"]
            ok &= (ca[:, None] == cb[None, :]) | (down[ca][:, None] & up[cb][None, :])
        if s["cap"] is not None:
            ok &= (s["c"] + 1 <= s["cap"])[None, :]
        return ok

    def errors(s, hs, a_idx):
        gram, g, w = s["gram"], s["g"], s["w"]
        diag = np.diag(gram)
        p = hs @ m
        dt = w * (g[None, :] - g[a_idx, None])
        dm = w * (p[None, :] - p[a_idx, None])
        cross = gram[a_idx, :]
        dd = w * w * (diag[None, :] + diag[a_idx, None] - (cross + cross))
        mt2 = mt + dt
        mm2 = mm + (dm + dm) + dd
        with np.errstate(divide="ignore", invalid="ignore"):
            e2 = np.where((mt2 > 0) & (mm2 > 0), tt - mt2 * mt2 / mm2, tt)
        e2[np.arange(len(a_idx)), a_idx] = np.inf      # no move from a building to itself
        return e2

    def prepare(s):
        hs = h_fit[s["idx"]]
        if s["gram"] is None:
            s["gram"] = hs @ hs.T
            s["g"] = hs @ t_fit
        return hs

    def apply(s, hs, a, b):
        nonlocal m, mt, mm, err
        s["c"][a] -= 1
        s["c"][b] += 1
        if s["res"]:
            W[s["ci"][a]] -= s["w"]
            W[s["ci"][b]] += s["w"]
        m += s["w"] * (hs[b] - hs[a])
        mt, mm = float(m @ t_fit), float(m @ m)
        err = tt - mt * mt / mm

    repair_moves, repair_stuck, compensations = 0, 0, 0
    err_start = err

    def compensate(k, skip):
        """One move into class k in another shape of homes, allowed by both limits, lowest error."""
        nonlocal compensations
        best = None
        for t in shapes:
            if t is skip or not t["res"] or len(t["idx"]) <= 1 or not (t["ci"] == k).any():
                continue
            a_idx = np.nonzero((t["c"] > 0) & (t["ci"] != k))[0]
            if not len(a_idx):
                continue
            hs = prepare(t)
            e2 = errors(t, hs, a_idx)
            e2[~masks(t, a_idx)] = np.inf
            e2[:, t["ci"] != k] = np.inf
            flat = int(np.argmin(e2))
            ia, ib = divmod(flat, e2.shape[1])
            if np.isfinite(e2[ia, ib]) and (best is None or e2[ia, ib] < best[0]):
                best = (e2[ia, ib], t, hs, a_idx[ia], ib)
        if best is None:
            return False
        _e, t, hs, a, b = best
        apply(t, hs, a, b)
        compensations += 1
        return True

    if caps:
        for s in shapes:
            if len(s["idx"]) <= 1:
                continue
            while s["c"].max() > s["cap"]:
                hs = prepare(s)
                a = int(np.argmax(s["c"]))
                a_idx = np.array([a])
                e2 = errors(s, hs, a_idx)
                e2[~masks(s, a_idx)] = np.inf
                if s["res"]:
                    # Keep the mix: the same class first, else the class furthest below the reference.
                    allowed = np.isfinite(e2[0])
                    same = allowed & (s["ci"] == s["ci"][a])
                    if same.any():
                        e2[0, ~same] = np.inf
                    elif allowed.any():
                        gaps = W / Wtot - ref
                        k = min(set(s["ci"][allowed].tolist()), key=lambda x: (gaps[x], x))
                        e2[0, s["ci"] != k] = np.inf
                b = int(np.argmin(e2[0]))
                if not np.isfinite(e2[0, b]):
                    if heat and s["res"] and compensate(s["ci"][a], s):
                        continue
                    repair_stuck += 1
                    break
                apply(s, hs, a, b)
                repair_moves += 1
    err_after_repair = err
    rng = np.random.default_rng(seed)
    passes, moves, history = 0, 0, [(0.0, 0, err)]
    while True:
        moved_pass = 0
        for j in rng.permutation(len(shapes)):
            s = shapes[j]
            if len(s["idx"]) <= 1:
                continue
            hs = prepare(s)
            while True:
                a_idx = np.nonzero(s["c"] > 0)[0]
                e2 = errors(s, hs, a_idx)
                if heat or caps:
                    e2[~masks(s, a_idx)] = np.inf
                flat = int(np.argmin(e2))
                ia, ib = divmod(flat, e2.shape[1])
                if not e2[ia, ib] < err - minimum_gain * tt:
                    break
                apply(s, hs, a_idx[ia], ib)
                moves += 1
                moved_pass += 1
            if time.time() - t0 > time_limit:
                break
        passes += 1
        history.append((time.time() - t0, moves, err))
        if log:
            log(f"pass {passes}: moves {moved_pass} (total {moves}), fit error {err:.6e}, {time.time() - t0:.0f} s")
        if moved_pass == 0 or time.time() - t0 > time_limit or (max_passes and passes >= max_passes):
            break
    stop = ("no move helps" if moved_pass == 0 else "time limit" if time.time() - t0 > time_limit else "pass cap")
    out = {}
    for s in shapes:
        out[s["key"]] = [(s["subset"][j], int(s["c"][j])) for j in np.nonzero(s["c"])[0]]
    return out, {"passes": passes, "moves": moves, "stop": stop, "fit_sse_start": err_start,
                 "fit_sse_end": err, "seconds": time.time() - t0, "history": history,
                 "repair_moves": repair_moves, "repair_shapes_stuck": repair_stuck,
                 "repair_compensating_moves": compensations,
                 "fit_sse_after_repair": err_after_repair,
                 "heat_gap_end_pp": [float(x) for x in PERCENT * (W / Wtot - ref)]}


def gate(d: Data, alloc: dict, tolerance: float, heat: bool, share) -> dict:
    """The checks of one allocation: matched sets, counts, recipe totals, heating shares, caps.

    Returns the row of results with ``passed`` (bool). Checked: no building
    outside its shape's matched set; every shape's counts positive and adding up
    to its customers; every shape of ``d`` present; per representative the
    customers equal the recipe's; with ``heat`` the weighted class shares within
    ``tolerance`` of the reference; with ``share`` no shape over its cap.
    """
    classes = d.classes
    sh = d.sh.set_index(["representative", "shape"])
    outside, bad_count, over_cap, over_nominal = 0, 0, 0, 0
    caps = caps_of(d, share) if share else None
    W = {c: 0.0 for c in classes}
    per_rep = {}
    for key, items in alloc.items():
        r = sh.loc[key]
        cands = set(r["candidates"])
        outside += sum(b not in cands for b, _c in items)
        n = sum(c for _b, c in items)
        bad_count += int(n != r["customers"] or any(c <= 0 for _b, c in items))
        per_rep[key[0]] = per_rep.get(key[0], 0) + n
        if r["sector"] == HOMES:
            for b, c in items:
                W[d.cls[(HOMES, b)]] += c * float(r["w"])
        if caps:
            top = max(c for _b, c in items)
            over_cap += int(top > caps[key][0])
            over_nominal += int(top > caps[key][1])
    missing = len(set(sh.index) - set(alloc))
    rep_ok = all(per_rep.get(k, 0) == v for k, v in d.recipe_customers.items())
    total = sum(per_rep.values())
    wt = sum(W.values())
    shares = {c: W[c] / wt for c in classes} if wt > 0 else {c: float("nan") for c in classes}
    gaps = {c: PERCENT * (shares[c] - float(d.recs[c])) for c in classes}
    heat_ok = all(abs(v) <= PERCENT * float(tolerance) for v in gaps.values())
    below = sum(v[-1] for v in caps.values()) if caps else 0
    ok = (outside == 0 and bad_count == 0 and missing == 0 and rep_ok and total == int(d.sh["customers"].sum())
          and (heat_ok or not heat) and (over_cap == 0 or not share))
    return {"shapes": len(alloc), "shapes_missing": missing, "buildings_outside_set": outside,
            "shapes_count_wrong": bad_count, "customers": total, "per_representative_equal_recipe": rep_ok,
            "heating_limit": heat, "diversity_share": str(share) if share else "", "shapes_over_cap": over_cap,
            "shapes_over_nominal_cap": over_nominal, "shapes_below_limit_for_lack": below, "heat_ok": heat_ok,
            **{f"share_weighted_{c}": shares[c] for c in classes},
            **{f"reference_share_{c}": float(d.recs[c]) for c in classes},
            **{f"gap_weighted_pp_{c}": gaps[c] for c in classes}, "passed": bool(ok)}


def require_gate(row: dict) -> None:
    """Stop with the failed checks of ``gate`` named, when one failed."""
    if row["passed"]:
        return
    failed = []
    if row["buildings_outside_set"]:
        failed.append(f"{row['buildings_outside_set']} buildings outside the matched set of their shape")
    if row["shapes_count_wrong"]:
        failed.append(f"{row['shapes_count_wrong']} shapes whose counts do not add up to their customers")
    if row["shapes_missing"]:
        failed.append(f"{row['shapes_missing']} shapes without a building")
    if not row["per_representative_equal_recipe"]:
        failed.append("a representative whose customers differ from its recipe")
    if row["heating_limit"] and not row["heat_ok"]:
        gaps = ", ".join(f"{k[len('gap_weighted_pp_'):]} {v:+.3f}" for k, v in row.items() if k.startswith("gap_weighted_pp_"))
        failed.append(f"heating shares outside the tolerance (gaps in points: {gaps})")
    if row["diversity_share"] and row["shapes_over_cap"]:
        failed.append(f"{row['shapes_over_cap']} shapes with a building over the cap")
    if not failed:
        failed.append(f"{row['customers']} customers placed, not the customers of the shapes")
    raise ChoiceError("the building choice fails its checks: " + "; ".join(failed))


def allocation_table(d: Data, alloc: dict) -> pd.DataFrame:
    """One row per (representative, shape, building) with a count, in the order of the search."""
    rows = []
    sh = d.sh.set_index(["representative", "shape"])
    for (rep, shape), items in alloc.items():
        r = sh.loc[(rep, shape)]
        for b, c in items:
            meta = d.b.iloc[d.row[(r["sector"], b)]]
            rows.append({"representative": rep, "shape": shape, "sector": r["sector"], "bldg_id": b, "count": c,
                         "building_annual_meta_kwh": float(meta["annual_meta_kwh"]),
                         "shape_annual_kwh": float(r["shape_annual_kwh"]),
                         "heat_class": meta["heat_class"] if r["sector"] == HOMES else ""})
    return pd.DataFrame(rows)


def check_list(table: pd.DataFrame, shapes: pd.DataFrame, where: str) -> None:
    """Stop when the building list of one case breaks a rule of the coupling's reader.

    ``table``: the list (``LIST_COLUMNS``). ``shapes``: the rows of ``Data.sh`` of
    the case's representative. Rules: every shape of the case is listed; every
    ``bldg_id`` is in its shape's matched set; per shape the counts add up to the
    shape's customers.
    """
    if list(table.columns) != LIST_COLUMNS:
        raise ChoiceError(f"{where}: the columns are {list(table.columns)}, not {LIST_COLUMNS}")
    known = shapes.set_index("shape")
    if set(table["representative"]) - set(shapes["representative"]):
        raise ChoiceError(f"{where}: a row names a representative that is not the case's")
    listed = set(table["shape"])
    missing = sorted(set(known.index) - listed)
    if missing:
        raise ChoiceError(f"{where}: {len(missing)} shapes of the case are not listed, first {missing[0]}")
    extra = sorted(listed - set(known.index))
    if extra:
        raise ChoiceError(f"{where}: {len(extra)} listed shapes are not shapes of the case, first {extra[0]}")
    for shape, part in table.groupby("shape", sort=True):
        r = known.loc[shape]
        outside = sorted(set(part["bldg_id"].astype(int)) - set(r["candidates"]))
        if outside:
            raise ChoiceError(f"{where}: shape {shape}: building {outside[0]} is not in the shape's matched set")
        if int(part["count"].sum()) != int(r["customers"]) or (part["count"] <= 0).any():
            raise ChoiceError(f"{where}: shape {shape}: the counts add up to {int(part['count'].sum())}, "
                              f"the shape has {int(r['customers'])} customers")
        if part["sector"].ne(r["sector"]).any():
            raise ChoiceError(f"{where}: shape {shape}: the sector differs from the shape's")
