#!/usr/bin/env python3
"""Out-of-sample (OOS) merge for the expanded Paper ML backtest.

The packaged ML models were trained before 2025-12-08 16:00 UTC.  The normal
Expanded-Backtest starts each coin at its first 1m candle, so its metrics mix
training and OOS history.  This script re-runs the 10-slot admission and the
singular rule only on signals at/after the model OOS boundary and writes a
separate payload under ``results/oos_2025-12``.

Run:
    python Expanded-Backtest/merge_oos.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "Singular-Backtest"))

from data import CACHE, INITIAL_TL, MAX_OPEN, PACKAGE, RESULTS, STAKE_TL, WORKBOOK
from fast_admit import admit_portfolio, apply_singular
from report import aggregate, write_payload
from trade_sim import add_pnl

CUTOFF_UTC = pd.Timestamp("2025-12-08 16:00:00", tz="UTC")
CUTOFF_MS = int(CUTOFF_UTC.timestamp() * 1000)
OUT = RESULTS / "oos_2025-12"


def load_specs() -> list:
    """Workbook scenario specs without loading the LightGBM artifacts."""
    frame = pd.read_excel(WORKBOOK, sheet_name="Pozitif_Sonuclar")
    specs = []
    for row in frame.itertuples(index=False):
        threshold = getattr(row, "threshold")
        specs.append(SimpleNamespace(
            scenario_id=int(getattr(row, "scenario_id")),
            scenario=str(getattr(row, "scenario")),
            timeframe=str(getattr(row, "timeframe")),
            strategy=str(getattr(row, "strategy")),
            filter_name=str(getattr(row, "filter")),
            threshold=None if pd.isna(threshold) else float(threshold),
        ))
    return specs


def main() -> None:
    started = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    specs = load_specs()
    by_sid = {s.scenario_id: s for s in specs}
    spec_cols = {
        sid: (s.scenario, s.strategy, s.filter_name, s.threshold)
        for sid, s in by_sid.items()
    }

    normal_parts: list[pd.DataFrame] = []
    total_raw = 0
    total_oos_raw = 0
    total_accepted = 0
    for index, sid in enumerate(sorted(by_sid), 1):
        files = sorted((CACHE / "by_scenario" / f"scenario_id={sid}").glob("*.parquet"))
        if not files:
            continue
        frame = pd.read_parquet(files)
        total_raw += len(frame)
        frame = frame[frame["signal_time"] >= CUTOFF_MS]
        total_oos_raw += len(frame)
        if frame.empty:
            continue
        # Always recompute the cost layer so cached candidates produced with
        # older fee assumptions are re-priced with the current model.
        frame = add_pnl(frame)
        admitted = admit_portfolio(frame, MAX_OPEN)
        total_accepted += len(admitted)
        if not admitted.empty:
            normal_parts.append(admitted)
        if index % 20 == 0:
            print(f"  scenario {index}/{len(by_sid)} raw={total_raw:,} "
                  f"oos_admitted={total_accepted:,} sec={time.time() - started:.1f}",
                  flush=True)

    normal = pd.concat(normal_parts, ignore_index=True) if normal_parts else pd.DataFrame()
    if normal.empty:
        raise RuntimeError("No OOS accepted trades")

    normal["scenario"] = normal["scenario_id"].map({sid: v[0] for sid, v in spec_cols.items()})
    normal["strategy"] = normal["scenario_id"].map({sid: v[1] for sid, v in spec_cols.items()})
    normal["filter"] = normal["scenario_id"].map({sid: v[2] for sid, v in spec_cols.items()})
    normal["threshold"] = normal["scenario_id"].map({sid: v[3] for sid, v in spec_cols.items()})
    for column in ("signal_time", "entry_time", "exit_time"):
        normal[column] = (
            pd.to_datetime(normal[column], unit="ms", utc=True)
            .dt.tz_convert("Europe/Istanbul").dt.tz_localize(None)
        )
    normal = normal.sort_values(
        ["scenario_id", "signal_time", "score"],
        ascending=[True, True, False], kind="mergesort",
    )
    print("applying singular rule", flush=True)
    singular = apply_singular(normal)

    normal.to_parquet(OUT / "normal_trades.parquet", index=False, compression="zstd")
    singular.to_parquet(OUT / "singular_trades.parquet", index=False, compression="zstd")

    meta = {
        "symbols": int(normal["symbol"].nunique()),
        "scenarios": int(normal["scenario_id"].nunique()),
        "scenario_names": int(normal["scenario"].nunique()),
        "strategies": int(normal["strategy"].nunique()),
        "start": str(normal["signal_time"].min()),
        "end": str(normal["exit_time"].max()),
        "scan_days": int((normal["exit_time"].max().normalize()
                          - normal["signal_time"].min().normalize()).days + 1),
        "oos_start_utc": CUTOFF_UTC.isoformat(),
        "oos_start_trt": CUTOFF_UTC.tz_convert("Europe/Istanbul").strftime("%Y-%m-%d %H:%M:%S"),
        "timeframes": sorted(normal["timeframe"].unique().tolist()),
        "source": "D:/1mdatabinance/1m (526 coin 1m arşivi; 58 coin CSV+parquet)",
        "stake_tl": STAKE_TL,
        "initial_tl": INITIAL_TL,
        "timezone": "Türkiye saati (UTC+3, kaynak dosyadaki gibi)",
        "warmup_bars": 200,
        "max_concurrent_positions": 10,
        "admission": "OOS başlangıcında boş portföyle kronolojik 10-slot kabul.",
        "commission": "4,5 bp/side (9 bp round trip).",
        "slippage": "2 bp/side (4 bp round trip), raw fiyatlara karşı.",
        "funding": "8 saatte %0,0108 sabit funding; 00:00/08:00/16:00 UTC settlementları, tüm timeframe'ler.",
        "unseen_symbol_handling": "Model symbol_map dışındaki coinler NaN kategori ile skorlanır.",
        "raw_candidates_all": int(total_raw),
        "raw_candidates_oos": int(total_oos_raw),
        "accepted_normal": int(len(normal)),
        "accepted_singular": int(len(singular)),
        "note": "Eğitim/validasyon dönemi hariç; yalnızca 2025-12-08 16:00 UTC sonrası sinyaller.",
    }
    payload = aggregate(normal, singular, specs, meta)
    write_payload(payload, OUT)
    (OUT / "run_manifest.json").write_text(
        json.dumps({"generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
                    "scope": "scenario", "meta": meta,
                    "normal_trades": int(len(normal)),
                    "singular_trades": int(len(singular))},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({"normal": len(normal), "singular": len(singular),
                      "scenarios": int(normal["scenario_id"].nunique()),
                      "start": meta["start"], "end": meta["end"],
                      "seconds": round(time.time() - started, 1)},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
