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
| 📄 [2026-12-17T05-48-11Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-17T05-48-11Z.md) | ✅ `success` | `2026-12-17` `09:18:11` |
| 📄 [2026-12-17T00-17-17Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-17T00-17-17Z.md) | ✅ `success` | `2026-12-17` `03:47:17` |
| 📄 [2026-12-17T00-02-10Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-17T00-02-10Z.md) | ✅ `success` | `2026-12-17` `03:32:10` |
| 📄 [2026-12-16T18-17-18Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-16T18-17-18Z.md) | ✅ `success` | `2026-12-16` `21:47:18` |
| 📄 [2026-12-16T17-11-02Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-16T17-11-02Z.md) | ✅ `success` | `2026-12-16` `20:41:02` |
| 📄 [2026-12-16T12-17-18Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-16T12-17-18Z.md) | ✅ `success` | `2026-12-16` `15:47:18` |
| 📄 [2026-12-16T06-17-18Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-16T06-17-18Z.md) | ✅ `success` | `2026-12-16` `09:47:18` |
| 📄 [2026-12-16T05-55-32Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-16T05-55-32Z.md) | ✅ `success` | `2026-12-16` `09:25:32` |
| 📄 [2026-12-15T00-11-53Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-15T00-11-53Z.md) | ✅ `success` | `2026-12-15` `03:41:53` |
| 📄 [2026-12-14T03-04-38Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-14T03-04-38Z.md) | ✅ `success` | `2026-12-14` `06:34:38` |

<!-- RUN_TABLE_END -->
