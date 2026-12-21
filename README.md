# TradingViewData

این پروژه برای جمع‌آوری و به‌روزرسانی دیتای بازار از TradingView ساخته شده است.

## ✨ نمای کلی
- منبع داده: `TradingView`
- خروجی: فایل‌های سالانه `Parquet`
- هدف: نگهداری دیتای سبک، قابل‌همگام‌سازی و قابل‌به‌روزرسانی

## 📥 دریافت داده

- Google Drive (دیتای اصلی):
  - https://drive.google.com/drive/folders/189HIU2eouf3Ftzil_0Nmm1fk1yAgs61B?usp=sharing

## 🗂️ ساختار ذخیره‌سازی

- مسیر فایل‌ها به‌صورت سالانه ذخیره می‌شود:
  - `data/tradingview/{BROKER}/{TIMEFRAME}/{SYMBOL}/{RUN_YEAR}.parquet`

## ⏱️ زمان‌بندی اجرا

- هر ساعت: جمع‌آوری رنج‌های `10R`, `100R`, `1000R`؛ در ساعت‌های غیر از اجرای `major` با حالت `minor`
- هر ۶ ساعت: اجرای `major` (همه تایم‌فریم‌ها + گزارش کامل)

علت دریافت ساعتی، تغییر مشاهده‌شدهٔ تاریخچهٔ رنج حتی برای دادهٔ حدود ۹۳ دقیقه قبل است؛ این تصمیم تضمینِ ثباتِ یک ساعت اخیر نیست. تشخیص منبع پیش از ذخیره، جلوی بازنویسی فایل اصلی با رنج منطبق با بازسازی M1 یا نامشخص را می‌گیرد. [تصمیم و شواهد ADR](docs/adr/0001-hourly-range-collection-and-source-guard.fa.md).

<!-- RUN_TABLE_START -->
## 🕒 آخرین اجراها

| گزارش | وضعیت | زمان اجرا (تهران) |
|---|---|---|
| 📄 [2026-12-21T06-17-27Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-21T06-17-27Z.md) | ✅ `success` | `2026-12-21` `09:47:27` |
| 📄 [2026-12-21T05-34-10Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-21T05-34-10Z.md) | ✅ `success` | `2026-12-21` `09:04:10` |
| 📄 [2026-12-21T00-17-24Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-21T00-17-24Z.md) | ✅ `success` | `2026-12-21` `03:47:24` |
| 📄 [2026-12-20T21-33-56Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-20T21-33-56Z.md) | ✅ `success` | `2026-12-21` `01:03:56` |
| 📄 [2026-12-20T18-17-24Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-20T18-17-24Z.md) | ✅ `success` | `2026-12-20` `21:47:24` |
| 📄 [2026-12-20T17-23-41Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-20T17-23-41Z.md) | ✅ `success` | `2026-12-20` `20:53:41` |
| 📄 [2026-12-20T13-30-40Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-20T13-30-40Z.md) | ✅ `success` | `2026-12-20` `17:00:40` |
| 📄 [2026-12-20T06-17-29Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-20T06-17-29Z.md) | ✅ `success` | `2026-12-20` `09:47:29` |
| 📄 [2026-12-20T04-55-36Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-20T04-55-36Z.md) | ✅ `success` | `2026-12-20` `08:25:36` |
| 📄 [2026-12-20T00-17-24Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-20T00-17-24Z.md) | ✅ `success` | `2026-12-20` `03:47:24` |

<!-- RUN_TABLE_END -->
