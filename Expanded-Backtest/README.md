# Expanded-Backtest — tüm coinler, ilk tarihten itibaren

Bu klasör, `paper-ml-bsh` paketindeki 219 senaryoyu **105 coinlik workbook
kapsamından çıkarıp** `D:\1mdatabinance\1m` arşivindeki tüm coinlere uygular.
Her coin kendi ilk 1m mumundan başlar; ortak bir başlangıç tarihi zorlanmaz.

## Kapsam

- Veri: `D:\1mdatabinance\1m` — 526 coin, 2020-01 → 2026-11-17, ~39,7 GB.
  Bazı aylar `.parquet`, bazıları `.csv` (UTF-8 BOM); ikisi de okunur.
- Senaryo: `BACKTEST_POSITIVE_METHODS_1M_EXECUTION.xlsx` içindeki 219 satır.
- Model: paketteki 83 LightGBM artifact'i (47 benzersiz timeframe + hedef).
- Timeframe: 5m, 15m, 1h, 4h; hepsi 1m arşivinden türetilir.
- Özellikler: `feature_generator_portable/feature_engine/features.py` ile
  birebir 132 özellik. BTC/ETH macro serileri ve 526 coinin piyasa hacmi payı
  aynı arşivden hesaplanır.
- Model `symbol_map` içinde olmayan coinler `NaN` kategori ile skorlanır.
  Bu, sembol özelliğinin öneminden dolayı bir yaklaşımdır; sonuçlarda
  `unseen_symbol_handling` alanında belirtilir.

## İşlem kuralları

- Sinyal, tamamlanmış timeframe mumunun kapanışında; giriş bir sonraki 1m
  mumun açılışında.
- Maliyet modeli tüm timeframe'lerde aynıdır: **4,5 bp komisyon/side**
  (9 bp round trip), **2 bp slippage/side** (4 bp round trip) ve **8 saatte
  %0,0108 sabit funding** (00:00/08:00/16:00 UTC settlementları).
- 4h girişi sinyal kapanışına göre modellenir; TP/SL sinyal kapanışına göredir.
- Her işlemde komisyon, slippage ve funding ayrı sütunlarda tutulur:
  `commission_tl`, `slippage_tl`, `funding_tl`, `total_cost_tl`.
- TP/SL 1m high/low ile izlenir; aynı mumda ikisi de vurulursa **stop-first**.
- Zaman aşımı: `horizon × timeframe dakikası`; çıkış son 1m mumun kapanışı.
- Normal portföy: senaryo başına 100.000 TL, işlem başına 10.000 TL, en fazla
  10 eşzamanlı pozisyon. Aynı coin üst üste binebilir (stackable).
- Singular: normal kabul edilen işlemler içinde aynı `scenario_id + symbol`
  için açık işlem varken gelen sinyal bloke edilir.

## Çalıştırma

```bash
# 1) Piyasa hacmi + BTC/ETH macro serileri (bir kez)
python Expanded-Backtest/prepare_context.py

# 2) Coin bazında özellik + tahmin + aday işlemler
python Expanded-Backtest/run_expanded.py run --workers 8

# 3) Senaryo bazında 10-slot kabul, singular kural, metrikler
python Expanded-Backtest/run_expanded.py merge

# 4) Workbook alt kümesiyle doğrulama
python Expanded-Backtest/validate.py

# 5) Maliyet katmanını güncel modelle yeniden fiyatla (opsiyonel)
python Expanded-Backtest/reprice_full.py
python Expanded-Backtest/reprice_oos.py
```

Yararlı bayraklar:

- `--symbols SNXUSDT,BTCUSDT` yalnızca seçilen coinler.
- `--limit 20` ilk N coin.
- `--force` mevcut coin çıktılarını yok sayıp yeniden üretir.
- `PREDICT_THREADS=6` her worker'ın LightGBM iş parçacığı sayısı.

`candidates/<SYMBOL>.done` işaretleri sayesinde çalışma kesilirse kaldığı
yerden devam eder; tamamlanmış timeframe parquetleri yeniden üretilmez.

## Çıktılar

| Dosya | İçerik |
|---|---|
| `candidates/<SYMBOL>__<tf>.parquet` | Coin/timeframe bazında ham aday sinyaller ve simüle edilmiş çıkışlar |
| `cache/market_<tf>.parquet` | 526 coinin toplam quote volume serisi |
| `cache/macro_<tf>.parquet` | BTC/ETH macro özellikleri |
| `cache/by_scenario/scenario_id=*` | Senaryo bazında partition edilmiş adaylar |
| `results/normal_trades.parquet` | 10-slot kuralı sonrası normal işlemler |
| `results/singular_trades.parquet` | Tek açık işlem kuralı sonrası işlemler |
| `results/singular_results.json` | Dashboard payload'ı (219 senaryo + coin kırılımı) |
| `results/run_manifest.json` | Kapsam, satır sayıları, veri/model notları |
| `results/validation.json` | Workbook alt kümesiyle karşılaştırma |
| `results/cost_summary.csv` | Maliyet kırılımı: komisyon, slippage, funding, işlem başına maliyet |
| `results/oos_2025-12/` | OOS trade/payload çıktıları (dashboard bu dilimi kullanır) |

## Doğrulama

`validate.py`, workbook'un 105 sembolünü ve 2025-12-09 → 2026-09-09 dönemini
filtreleyip aynı 10-slot kabul kuralını uygular. Amaç, genişletilmiş motorun
workbook sinyallerini yakalama oranını ve kabul edilen işlem eşleşmesini
ölçmektir.

## Sonuçlar (final)

- 526 coin, 77.48M ham aday → **1.977M normal** işlem (10-slot kuralı) →
  **1.070M singular** işlem (bloke oranı %45,9).
- Güncel maliyet modeliyle `retAll`: normal **+1003,33%**, singular **+503,25%**
  (219 senaryo × 100.000 TL toplam sermaye üzerinden). İşlem başına ortalama
  net getiri: normal **%1,1113**, singular **%1,0301**.
- Toplam maliyet: normal **28,40M TL**, singular **15,19M TL** (komisyon +
  slippage + funding); işlem başına ortalama **14,37 TL / 14,20 TL**.
- Workbook alt kümesiyle doğrulama: %95,3 ham sinyal kapsamı, %45,9 kabul
  eşleşmesi (genişletilmiş evren çok daha büyük olduğundan beklenen).
- Dashboard: `all-in-dashboard` içindeki 219 Paper ML satırı **106 coinlik
  eğitim evreni OOS** metrikleriyle güncellendi; `index.html` `ROWS`/`META`,
  CSV/XLSX ve `singular/summary.js` yeniden üretildi.

## OOS (model eğitim dışı)

Paket modelleri 2025-12-08 16:00 UTC öncesinde eğitildi. Tam geçmiş koşusu
eğitim/validasyon dönemini de içerdiği için dashboard'da yalnızca OOS dilimi
kullanılır:

```bash
# Adaylardan OOS portföyünü yeniden kurmak için:
python Expanded-Backtest/merge_oos.py

# Mevcut OOS işlem setini güncel maliyet modeliyle yeniden fiyatlamak için:
python Expanded-Backtest/reprice_oos.py
```

- Girdi: `cache/by_scenario` aday sinyalleri; `signal_time >= 2025-12-08 16:00 UTC`.
- 10-slot kabul OOS başlangıcında sıfırdan başlatılır; singular kural OOS akışına
  yeniden uygulanır.
- Çıktı: `results/oos_2025-12/` (`normal_trades.parquet`, `singular_trades.parquet`,
  `singular_results.json`, `cost_summary.csv`).
- Sonuç: **444.879 normal**, **221.424 singular** işlem (219 senaryo), **345
  taranan gün**.
- İşlem başına ortalama net getiri: normal **%0,4725**, singular **%0,1738**.
- Toplam maliyet: normal **6,28M TL**, singular **3,10M TL**; işlem başına
  ortalama **14,12 TL / 14,00 TL**.
- Ortalama işlemde kalış: normal **8,13 saat**, singular **7,57 saat**.

Not: 219 senaryo paketlenmiş OOS backtest döneminde pozitif olduğu için seçildi;
bu seçim yanlılığı OOS sonuçlarında da kısmen devam eder.

## 106 coin (model `symbol_map`) OOS

Paketlenmiş modeller yalnızca **106 sembol** ile eğitildi. 526 coinlik geniş
evrende `symbol_map` dışındaki 420 coin `NaN` kategoriyle skorlanıyor; bu
coinlerin 2026 sonuçları maliyet sonrası negatif. Dashboard'daki Paper ML
satırları artık yalnızca eğitim evreniyle sınırlı bu koşuyu kullanır:

```bash
python Expanded-Backtest/backtest_seen106.py
```

- Girdi: `candidates/<SYMBOL>__<tf>.parquet`, yalnızca 106 eğitim sembolü;
  `signal_time >= 2025-12-08 16:00 UTC`.
- 10-slot kabul ve singular kural 106 coin evreninde yeniden uygulanır.
- Çıktı: `results/oos_2025-12_seen106/`.
- Sonuç: **249.566 normal**, **85.430 singular** işlem (219 senaryo, 106 coin,
  345 taranan gün).
- İşlem başına ortalama net getiri: normal **%1,2301**, singular **%0,8738**.
- Toplam maliyet: normal **3,64M TL**, singular **1,24M TL**; işlem başına
  ortalama **14,59 TL / 14,51 TL**.
- Ortalama işlemde kalış: normal **11,14 saat**, singular **10,88 saat**.

## Notlar

- Zaman damgaları TRT (UTC+3) olarak raporlanır; 1m arşivi UTC'dir.
- Funding gerçek funding verisi değil, tüm timeframe'lerde sabit %0,0108/8s
  yaklaşımıdır; 00:00/08:00/16:00 UTC settlementları sayılır.
- Kaynak arşivde eksik aylar varsa ilgili coinin serisi atlanır; mumlar
  forward-fill edilmez.
- Bu çalışma yatırım tavsiyesi değildir.
