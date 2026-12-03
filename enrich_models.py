#!/usr/bin/env python3
"""Enrich the OpenRouter model catalog CSV with cost/rank columns.

Reads or_all_models.csv (flattened /api/v1/models dump) and appends:
  combined_cost      = wp * prompt_per_M + wc * completion_per_M
                       ($0/free models excluded -> blank;
                        combined_cost > cap excluded -> blank)
  intelligence_norm  min-max normalized intelligence_index (blank if missing)
  coding_norm        min-max normalized coding_index (blank if missing)
  agentic_norm       min-max normalized agentic_index (blank if missing)
  cost_norm          min-max normalized combined_cost, INVERTED
                       (cheaper -> higher). Blank where combined_cost blank.
                       If min == max over surviving rows, blank.
  rank_norm          cost_norm * max(intelligence_norm, coding_norm);
                       blank if any ingredient is missing
  rank               integer ordinal (1 = best) over rows with
                       Int_Cost_Ratio, descending. Blank elsewhere.
  Int_Cost_Ratio     max(intelligence_norm, coding_norm, agentic_norm)^2
                       / combined_cost (raw $, NOT cost_norm); blank where
                       combined_cost or the indices are missing.
  Coding_Cost_Ratio  coding_norm^2 / combined_cost (raw $); per-role score
  Agentic_Cost_Ratio agentic_norm^2 / combined_cost   for alias mapping:
  Intel_Cost_Ratio   intelligence_norm^2 / combined_cost  each router role
                       ranks on its own benchmark axis, not the blended max.
                       Blank where that index or combined_cost is missing.

Excluded rows ($0 / over cap) remain in the file as rows, with the new
columns blank. No reordering, no dedup.
"""

import argparse
import csv
import sys
from pathlib import Path


def parse_float(value):
    """CSV field -> float or None ('' / unparseable -> None)."""
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def fmt(value):
    """float or None -> CSV string ('' for None)."""
    if value is None:
        return ""
    return f"{value:.6f}"


def minmax_norm(values):
    """List of floats-or-None -> list of norms-or-None, min-max over
    non-None entries; None if fewer than 2 distinct values."""
    present = [v for v in values if v is not None]
    if not present:
        return [None] * len(values)
    lo, hi = min(present), max(present)
    if lo == hi:
        return [None] * len(values)
    return [None if v is None else (v - lo) / (hi - lo) for v in values]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--input", default="or_all_models.csv",
                    help="input CSV (default: or_all_models.csv)")
    ap.add_argument("--output", default="or_all_models_enriched.csv",
                    help="output CSV (default: or_all_models_enriched.csv)")
    ap.add_argument("--wp", type=float, default=0.75,
                    help="prompt cost weight (default 0.75)")
    ap.add_argument("--wc", type=float, default=0.25,
                    help="completion cost weight (default 0.25)")
    ap.add_argument("--cap", type=float, default=10.0,
                    help="max combined_cost kept for ranking (default 10)")
    args = ap.parse_args()

    in_path = Path(args.input).expanduser()
    out_path = Path(args.output).expanduser()

    with in_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        fields = list(reader.fieldnames or [])

    # combined_cost, blank for $0/missing prices or over-cap
    combined = []
    for r in rows:
        pin = parse_float(r.get("prompt_per_M"))
        pout = parse_float(r.get("completion_per_M"))
        if pin is None or pout is None:
            combined.append(None)
            continue
        if pin == 0.0 and pout == 0.0:
            combined.append(None)  # $0/free excluded
            continue
        c = args.wp * pin + args.wc * pout
        if c <= 0.0:
            combined.append(None)  # one-sided free pricing
            continue
        if c > args.cap:
            combined.append(None)  # over cap, excluded from ranking
            continue
        combined.append(c)

    idx_cols = ["intelligence_index", "coding_index", "agentic_index"]
    norms = {}
    for col in idx_cols:
        vals = [parse_float(r.get(col)) for r in rows]
        norms[col] = minmax_norm(vals)
    cost_norm = minmax_norm([-c if c is not None else None for c in combined])

    rank_norm = []
    for i, r in enumerate(rows):
        cn = cost_norm[i]
        ints = [norms[c][i] for c in idx_cols]
        best = max((v for v in ints if v is not None), default=None)
        if cn is None or best is None:
            rank_norm.append(None)
        else:
            rank_norm.append(cn * best)

    # Int_Cost_Ratio: max(int, coding, agentic norm)^2 / combined_cost (raw $)
    # (squared numerator weights smarter models disproportionately;
    #  raw combined_cost denominator, not the normalized cost_norm)
    int_cost_ratio = []
    for i, r in enumerate(rows):
        c = combined[i]
        ints = [norms[col][i] for col in idx_cols]
        best = max((v for v in ints if v is not None), default=None)
        if c is None or best is None:
            int_cost_ratio.append(None)
        else:
            # combined_cost is always > 0 when set ($0/over-cap rows are None)
            int_cost_ratio.append(best * best / c)

    # per-role ratios: norm^2 / combined_cost (raw $)
    # key = (output column, norm lookup column)
    role_ratios = {col: [] for col in ("Coding_Cost_Ratio",
                                       "Agentic_Cost_Ratio",
                                       "Intel_Cost_Ratio")}
    for i, r in enumerate(rows):
        c = combined[i]
        for out_col in role_ratios:
            idx_col = {"Coding_Cost_Ratio": "coding_index",
                       "Agentic_Cost_Ratio": "agentic_index",
                       "Intel_Cost_Ratio": "intelligence_index"}[out_col]
            v = norms[idx_col][i]
            if c is None or v is None:
                role_ratios[out_col].append(None)
            else:
                # combined_cost is always > 0 when set
                role_ratios[out_col].append(v * v / c)

    # integer ordinal over rows with Int_Cost_Ratio, descending
    order = sorted(
        (i for i, v in enumerate(int_cost_ratio) if v is not None),
        key=lambda i: (-int_cost_ratio[i], rows[i].get("id", "")),
    )
    rank = {}
    for pos, i in enumerate(order, start=1):
        rank[i] = pos

    new_fields = ["combined_cost", "intelligence_norm", "coding_norm",
                  "agentic_norm", "cost_norm", "rank_norm", "rank",
                  "Int_Cost_Ratio", "Coding_Cost_Ratio",
                  "Agentic_Cost_Ratio", "Intel_Cost_Ratio"]
    for f_ in new_fields:
        if f_ not in fields:
            fields.append(f_)

    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for i, r in enumerate(rows):
            r["combined_cost"] = fmt(combined[i])
            r["intelligence_norm"] = fmt(norms["intelligence_index"][i])
            r["coding_norm"] = fmt(norms["coding_index"][i])
            r["agentic_norm"] = fmt(norms["agentic_index"][i])
            r["cost_norm"] = fmt(cost_norm[i])
            r["rank_norm"] = fmt(rank_norm[i])
            r["rank"] = str(rank[i]) if i in rank else ""
            r["Int_Cost_Ratio"] = fmt(int_cost_ratio[i])
            for out_col in ("Coding_Cost_Ratio", "Agentic_Cost_Ratio",
                            "Intel_Cost_Ratio"):
                r[out_col] = fmt(role_ratios[out_col][i])
            writer.writerow(r)

    n_cost = sum(v is not None for v in combined)
    n_rank = sum(v is not None for v in rank_norm)
    print(f"rows: {len(rows)} | combined_cost set: {n_cost} | "
          f"ranked: {n_rank} | wrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
