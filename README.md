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
| 📄 [2026-12-24T05-59-31Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-24T05-59-31Z.md) | ✅ `success` | `2026-12-24` `09:29:31` |
| 📄 [2026-12-24T00-17-27Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-24T00-17-27Z.md) | ✅ `success` | `2026-12-24` `03:47:27` |
| 📄 [2026-12-23T22-53-52Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-23T22-53-52Z.md) | ✅ `success` | `2026-12-24` `02:23:52` |
| 📄 [2026-12-23T18-17-28Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-23T18-17-28Z.md) | ✅ `success` | `2026-12-23` `21:47:28` |
| 📄 [2026-12-23T13-43-13Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-23T13-43-13Z.md) | ✅ `success` | `2026-12-23` `17:13:13` |
| 📄 [2026-12-23T12-17-34Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-23T12-17-34Z.md) | ✅ `success` | `2026-12-23` `15:47:34` |
| 📄 [2026-12-23T06-17-26Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-23T06-17-26Z.md) | ✅ `success` | `2026-12-23` `09:47:26` |
| 📄 [2026-12-23T05-57-22Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-23T05-57-22Z.md) | ✅ `success` | `2026-12-23` `09:27:22` |
| 📄 [2026-12-23T00-17-24Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-23T00-17-24Z.md) | ✅ `success` | `2026-12-23` `03:47:24` |
| 📄 [2026-12-22T23-02-14Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-22T23-02-14Z.md) | ✅ `success` | `2026-12-23` `02:32:14` |

<!-- RUN_TABLE_END -->
