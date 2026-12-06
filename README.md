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
| 📄 [2026-12-06T06-59-41Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-06T06-59-41Z.md) | ❌ `failed` | `2026-12-06` `10:29:41` |
| 📄 [2026-12-05T20-14-25Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-05T20-14-25Z.md) | ❌ `failed` | `2026-12-05` `23:44:25` |
| 📄 [2026-12-05T07-12-51Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-05T07-12-51Z.md) | ❌ `failed` | `2026-12-05` `10:42:51` |
| 📄 [2026-12-04T20-37-20Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-04T20-37-20Z.md) | ❌ `failed` | `2026-12-05` `00:07:20` |
| 📄 [2026-12-04T10-52-46Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-04T10-52-46Z.md) | ✅ `success` | `2026-12-04` `14:22:46` |
| 📄 [2026-12-04T07-41-47Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-04T07-41-47Z.md) | ❌ `failed` | `2026-12-04` `11:11:47` |
| 📄 [2026-12-03T06-50-41Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-03T06-50-41Z.md) | ❌ `failed` | `2026-12-03` `10:20:41` |
| 📄 [2026-12-02T01-54-43Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-02T01-54-43Z.md) | ❌ `failed` | `2026-12-02` `05:24:43` |
| 📄 [2026-12-01T01-40-19Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-12-01T01-40-19Z.md) | ❌ `failed` | `2026-12-01` `05:10:19` |
| 📄 [2026-11-30T07-42-06Z.md](https://github.com/moosavimaleki/TradingViewData/blob/main/artifacts/tvdatafeed/2026-11-30T07-42-06Z.md) | ❌ `failed` | `2026-11-30` `11:12:06` |

<!-- RUN_TABLE_END -->
