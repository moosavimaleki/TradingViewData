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
| 📄 [2026-12-18T12-40-13Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-18T12-40-13Z.md) | ✅ `success` | `2026-12-18` `16:10:13` |
| 📄 [2026-12-18T12-17-25Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-18T12-17-25Z.md) | ✅ `success` | `2026-12-18` `15:47:25` |
| 📄 [2026-12-18T06-17-22Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-18T06-17-22Z.md) | ✅ `success` | `2026-12-18` `09:47:22` |
| 📄 [2026-12-18T05-16-13Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-18T05-16-13Z.md) | ✅ `success` | `2026-12-18` `08:46:13` |
| 📄 [2026-12-18T00-17-24Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-18T00-17-24Z.md) | ✅ `success` | `2026-12-18` `03:47:24` |
| 📄 [2026-12-17T22-02-02Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-17T22-02-02Z.md) | ✅ `success` | `2026-12-18` `01:32:02` |
| 📄 [2026-12-17T18-17-16Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-17T18-17-16Z.md) | ✅ `success` | `2026-12-17` `21:47:16` |
| 📄 [2026-12-17T12-58-01Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-17T12-58-01Z.md) | ✅ `success` | `2026-12-17` `16:28:01` |
| 📄 [2026-12-17T12-17-26Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-17T12-17-26Z.md) | ✅ `success` | `2026-12-17` `15:47:26` |
| 📄 [2026-12-17T06-17-23Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-17T06-17-23Z.md) | ✅ `success` | `2026-12-17` `09:47:23` |

<!-- RUN_TABLE_END -->
