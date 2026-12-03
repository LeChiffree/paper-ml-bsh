#!/usr/bin/env python3
"""Re-price the existing OOS Paper ML trade set with the current cost model.

The 1m TP/SL exits are already simulated in
``results/oos_2025-12/normal_trades.parquet`` and
``results/oos_2025-12/singular_trades.parquet``.  Admission depends only on
signal/exit times, so re-pricing those exact trades is equivalent to re-running
the portfolio layer with the new commission/slippage/funding assumptions.

Cost model:
  * commission: 4.5 bp per side (9 bp round trip)
  * slippage:   2 bp per side (4 bp round trip), measured against raw prices
  * funding:    0.0108% of stake per 8h settlement (00/08/16 UTC), all TFs

Run:
    python Expanded-Backtest/reprice_oos.py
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
from merge_oos import CUTOFF_UTC, OUT, load_specs  # noqa: E402
from report import aggregate, write_payload  # noqa: E402
from trade_sim import add_pnl  # noqa: E402


def cost_rows(frame: pd.DataFrame, sample: str) -> list[dict]:
    rows: list[dict] = []
    groups = list(frame.groupby("timeframe", sort=True)) + [("ALL", frame)]
    for timeframe, group in groups:
        rows.append({
            "sample": sample,
            "timeframe": timeframe,
            "trades": int(len(group)),
            "gross_pnl_tl": float(group["gross_pnl_tl"].sum()),
            "commission_tl": float(group["commission_tl"].sum()),
            "slippage_tl": float(group["slippage_tl"].sum()),
            "funding_tl": float(group["funding_tl"].sum()),
            "total_cost_tl": float(group["total_cost_tl"].sum()),
            "avg_cost_tl": float(group["total_cost_tl"].mean()),
            "avg_cost_bps": float(group["cost_bps"].mean()),
            "avg_hold_h": float(group["hold_hours"].mean()),
            "net_pnl_tl": float(group["net_pnl_tl"].sum()),
            "avg_net_return_pct": float(group["net_return_pct"].mean()),
            "win_rate": float((group["net_pnl_tl"] > 0).mean()),
        })
    return rows


def main() -> None:
    started = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    backup = OUT / "backup_old_costs"
    if not backup.exists():
        backup.mkdir(parents=True)
        for name in ("normal_trades.parquet", "singular_trades.parquet",
                     "singular_results.json", "run_manifest.json"):
            source = OUT / name
            if source.exists():
                shutil.copy2(source, backup / name)
        print(f"old OOS outputs backed up to {backup}", flush=True)

    normal = pd.read_parquet(OUT / "normal_trades.parquet")
    singular = pd.read_parquet(OUT / "singular_trades.parquet")
    normal = add_pnl(normal)
    singular = add_pnl(singular)
    normal.to_parquet(OUT / "normal_trades.parquet", index=False,
                      compression="zstd")
    singular.to_parquet(OUT / "singular_trades.parquet", index=False,
                        compression="zstd")

    old_manifest = json.loads(
        (OUT / "run_manifest.json").read_text(encoding="utf-8")
    )
    meta = dict(old_manifest.get("meta", {}))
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
        "oos_start_utc": CUTOFF_UTC.isoformat(),
        "oos_start_trt": CUTOFF_UTC.tz_convert("Europe/Istanbul").strftime(
            "%Y-%m-%d %H:%M:%S"),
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
        "note": ("Eğitim/validasyon dönemi hariç; yalnızca 2025-12-08 16:00 "
                 "UTC sonrası sinyaller. Maliyet katmanı güncel modelle "
                 "yeniden hesaplandı; 1m TP/SL çıkışları korunmuştur."),
    })

    specs = load_specs()
    payload = aggregate(normal, singular, specs, meta)
    write_payload(payload, OUT)

    manifest = {
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "scope": "scenario",
        "meta": meta,
        "normal_trades": int(len(normal)),
        "singular_trades": int(len(singular)),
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
