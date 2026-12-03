#!/usr/bin/env python3
"""OOS backtest restricted to the 106 symbols used to train the packaged models.

This is the same 1m TP/SL engine and 10-slot/singular portfolio rules as the
expanded backtest, but the candidate universe is limited to the model
``symbol_map``.  The existing 526-coin results are left untouched.

Run:
    python Expanded-Backtest/backtest_seen106.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import joblib
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from data import (  # noqa: E402
    CANDIDATES,
    INITIAL_TL,
    MAX_OPEN,
    MODEL_DIR,
    RESULTS,
    STAKE_TL,
)
from merge_oos import CUTOFF_MS, CUTOFF_UTC, load_specs  # noqa: E402
from report import aggregate, write_payload  # noqa: E402
from trade_sim import add_pnl, admit_portfolio, apply_singular  # noqa: E402

OUT = RESULTS / "oos_2025-12_seen106"


def training_symbols() -> list[str]:
    model_path = next((MODEL_DIR / "5m" / "lightgbm").glob("*.joblib"))
    return sorted(joblib.load(model_path)["symbol_map"].keys())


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
    symbols = training_symbols()
    specs = load_specs()
    by_sid = {int(s.scenario_id): s for s in specs}
    spec_cols = {
        sid: (str(s.scenario), str(s.strategy), str(s.filter_name), s.threshold)
        for sid, s in by_sid.items()
    }
    print(f"training universe: {len(symbols)} symbols", flush=True)

    normal_parts: list[pd.DataFrame] = []
    total_raw = 0
    total_accepted = 0
    for tf in ("5m", "15m", "1h", "4h"):
        frames: list[pd.DataFrame] = []
        for index, symbol in enumerate(symbols, 1):
            path = CANDIDATES / f"{symbol}__{tf}.parquet"
            if not path.exists():
                continue
            frame = pd.read_parquet(path)
            frame = frame[frame["signal_time"] >= CUTOFF_MS]
            if frame.empty:
                continue
            frames.append(add_pnl(frame))
        if not frames:
            print(f"  {tf}: no OOS candidates", flush=True)
            continue
        tf_frame = pd.concat(frames, ignore_index=True)
        total_raw += len(tf_frame)
        print(f"  {tf}: {len(tf_frame):,} OOS candidates, "
              f"{tf_frame['scenario_id'].nunique()} scenarios", flush=True)
        for sid, group in tf_frame.groupby("scenario_id", sort=False):
            admitted = admit_portfolio(group)
            if admitted.empty:
                continue
            total_accepted += len(admitted)
            normal_parts.append(admitted)
        del tf_frame, frames

    normal = pd.concat(normal_parts, ignore_index=True) if normal_parts else pd.DataFrame()
    if normal.empty:
        raise RuntimeError("No OOS accepted trades for the 106-symbol universe")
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

    scan_days = int(
        (normal["exit_time"].max().normalize()
         - normal["signal_time"].min().normalize()).days + 1
    )
    meta = {
        "universe": "model symbol_map — 106 training symbols",
        "symbols": int(normal["symbol"].nunique()),
        "training_symbols": int(len(symbols)),
        "scenarios": int(normal["scenario_id"].nunique()),
        "scenario_names": int(normal["scenario"].nunique()),
        "strategies": int(normal["strategy"].nunique()),
        "start": str(normal["signal_time"].min()),
        "end": str(normal["exit_time"].max()),
        "scan_days": scan_days,
        "oos_start_utc": CUTOFF_UTC.isoformat(),
        "oos_start_trt": CUTOFF_UTC.tz_convert("Europe/Istanbul").strftime("%Y-%m-%d %H:%M:%S"),
        "timeframes": sorted(normal["timeframe"].unique().tolist()),
        "source": "D:/1mdatabinance/1m — yalnızca model symbol_map (106 coin)",
        "stake_tl": STAKE_TL,
        "initial_tl": INITIAL_TL,
        "timezone": "Türkiye saati (UTC+3, kaynak dosyadaki gibi)",
        "warmup_bars": 200,
        "max_concurrent_positions": MAX_OPEN,
        "admission": "OOS başlangıcında boş portföyle kronolojik 10-slot kabul; yalnızca 106 eğitim coin.",
        "commission": "4,5 bp/side (9 bp round trip).",
        "slippage": "2 bp/side (4 bp round trip), raw fiyatlara karşı.",
        "funding": "8 saatte %0,0108 sabit funding; 00:00/08:00/16:00 UTC settlementları, tüm timeframe'ler.",
        "cost_model": {
            "commission_bps_per_side": 4.5,
            "slippage_bps_per_side": 2.0,
            "funding_pct_per_8h": 0.0108,
            "funding_settlements_utc": ["00:00", "08:00", "16:00"],
        },
        "unseen_symbol_handling": "Yok; 526 coinin 420 unseen kısmı bu backteste dahil edilmedi.",
        "raw_candidates_oos": int(total_raw),
        "accepted_normal": int(len(normal)),
        "accepted_singular": int(len(singular)),
        "note": "Eğitim coinleriyle sınırlı OOS; 2025-12-08 16:00 UTC sonrası sinyaller.",
    }

    payload = aggregate(normal, singular, specs, meta)
    write_payload(payload, OUT)
    (OUT / "run_manifest.json").write_text(
        json.dumps({
            "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
            "scope": "scenario",
            "meta": meta,
            "normal_trades": int(len(normal)),
            "singular_trades": int(len(singular)),
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    costs = pd.DataFrame(cost_rows(normal, "normal") + cost_rows(singular, "singular"))
    costs.to_csv(OUT / "cost_summary.csv", index=False, sep=";",
                 encoding="utf-8-sig", decimal=",")

    print(json.dumps({
        "symbols": int(normal["symbol"].nunique()),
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
