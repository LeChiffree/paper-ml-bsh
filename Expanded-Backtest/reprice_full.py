#!/usr/bin/env python3
"""Re-price the full-history Paper ML trade set with the current cost model.

This is the full-history companion to ``reprice_oos.py``.  The 1m TP/SL exits
are already simulated; only the commission/slippage/funding layer is recomputed.

Run:
    python Expanded-Backtest/reprice_full.py
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from data import INITIAL_TL, STAKE_TL  # noqa: E402
from merge_oos import load_specs  # noqa: E402
from report import aggregate, write_payload  # noqa: E402
from reprice_oos import cost_rows  # noqa: E402
from trade_sim import add_pnl  # noqa: E402

OUT = HERE / "results"
BACKUP = Path(r"C:\Users\GIGABAYT\AppData\Local\Temp\opencode\paper_ml_full_cost_backup")


def main() -> None:
    started = time.time()
    BACKUP.mkdir(parents=True, exist_ok=True)
    for name in ("singular_results.json", "run_manifest.json",
                 "singular_coins.csv", "singular_scenarios.csv",
                 "singular_scenario_names.csv", "singular_strategies.csv"):
        source = OUT / name
        if source.exists() and not (BACKUP / name).exists():
            shutil.copy2(source, BACKUP / name)
    print(f"old tracked outputs backed up to {BACKUP}", flush=True)

    normal = pd.read_parquet(OUT / "normal_trades.parquet")
    singular = pd.read_parquet(OUT / "singular_trades.parquet")
    normal = add_pnl(normal)
    singular = add_pnl(singular)
    normal.to_parquet(OUT / "normal_trades.parquet", index=False,
                      compression="zstd")
    singular.to_parquet(OUT / "singular_trades.parquet", index=False,
                        compression="zstd")

    old_payload = json.loads(
        (OUT / "singular_results.json").read_text(encoding="utf-8")
    )
    meta = dict(old_payload.get("data", {}))
    scan_days = int(
        (normal["exit_time"].max().normalize()
         - normal["signal_time"].min().normalize()).days + 1
    )
    meta.update({
        "symbols": int(normal["symbol"].nunique()),
        "scenarios": int(normal["scenario_id"].nunique()),
        "scenario_names": int(normal["scenario"].nunique()),
        "strategies": int(normal["strategy"].nunique()),
        "start": str(normal["signal_time"].min()),
        "end": str(normal["exit_time"].max()),
        "scan_days": scan_days,
        "timeframes": sorted(normal["timeframe"].unique().tolist()),
        "stake_tl": STAKE_TL,
        "initial_tl": INITIAL_TL,
        "commission": "4,5 bp/side (9 bp round trip).",
        "slippage": "2 bp/side (4 bp round trip), raw fiyatlara karşı.",
        "funding": ("8 saatte %0,0108 sabit funding; 00:00/08:00/16:00 UTC "
                    "settlementları, tüm timeframe'ler."),
        "cost_model": {
            "commission_bps_per_side": 4.5,
            "slippage_bps_per_side": 2.0,
            "funding_pct_per_8h": 0.0108,
            "funding_settlements_utc": ["00:00", "08:00", "16:00"],
        },
        "accepted_normal": int(len(normal)),
        "accepted_singular": int(len(singular)),
        "note": ("Tam geçmiş (2020-01 → 2026-11). Maliyet katmanı güncel "
                 "modelle yeniden hesaplandı; 1m TP/SL çıkışları korunmuştur."),
    })

    specs = load_specs()
    payload = aggregate(normal, singular, specs, meta)
    write_payload(payload, OUT)

    manifest = {
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "scope": "scenario",
        "source_rows": int(len(normal)),
        "accepted_rows": int(len(singular)),
        "blocked_rows": int(len(normal) - len(singular)),
        "meta": meta,
    }
    (OUT / "run_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    costs = pd.DataFrame(
        cost_rows(normal, "normal") + cost_rows(singular, "singular")
    )
    costs.to_csv(OUT / "cost_summary.csv", index=False, sep=";",
                 encoding="utf-8-sig", decimal=",")

    print(json.dumps({
        "normal": int(len(normal)),
        "singular": int(len(singular)),
        "scenarios": int(normal["scenario_id"].nunique()),
        "scan_days": scan_days,
        "start": meta["start"],
        "end": meta["end"],
        "normal_avg_ret_pct": round(float(normal["net_return_pct"].mean()), 4),
        "singular_avg_ret_pct": round(float(singular["net_return_pct"].mean()), 4),
        "normal_total_cost_tl": round(float(normal["total_cost_tl"].sum()), 2),
        "singular_total_cost_tl": round(float(singular["total_cost_tl"].sum()), 2),
        "seconds": round(time.time() - started, 1),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
