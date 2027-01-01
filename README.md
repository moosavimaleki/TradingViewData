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
| 📄 [2027-01-01T06-17-35Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2027-01-01T06-17-35Z.md) | ✅ `success` | `2027-01-01` `09:47:35` |
| 📄 [2027-01-01T00-17-20Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2027-01-01T00-17-20Z.md) | ✅ `success` | `2027-01-01` `03:47:20` |
| 📄 [2026-12-31T23-33-16Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-31T23-33-16Z.md) | ✅ `success` | `2027-01-01` `03:03:16` |
| 📄 [2026-12-31T18-17-20Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-31T18-17-20Z.md) | ✅ `success` | `2026-12-31` `21:47:20` |
| 📄 [2026-12-31T14-31-00Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-31T14-31-00Z.md) | ✅ `success` | `2026-12-31` `18:01:00` |
| 📄 [2026-12-31T12-17-27Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-31T12-17-27Z.md) | ✅ `success` | `2026-12-31` `15:47:27` |
| 📄 [2026-12-31T06-14-16Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-31T06-14-16Z.md) | ✅ `success` | `2026-12-31` `09:44:16` |
| 📄 [2026-12-31T00-17-27Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-31T00-17-27Z.md) | ✅ `success` | `2026-12-31` `03:47:27` |
| 📄 [2026-12-30T23-37-00Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-30T23-37-00Z.md) | ✅ `success` | `2026-12-31` `03:07:00` |
| 📄 [2026-12-30T18-17-25Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-30T18-17-25Z.md) | ✅ `success` | `2026-12-30` `21:47:25` |

<!-- RUN_TABLE_END -->
