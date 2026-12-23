# Global currency metadata (proposed)
Separate from legacy `currency.json`; no legacy bytes or URL change. Intended for the Android global reader tracked in maxqstudio/pretio#141. New schema: `pretio.currency.global.v1`, schema_version 1, revision and currency rows use the existing field shape, bounded at 200 distinct currency codes, 249 canonical market mappings. A currency can serve multiple countries; each supported country maps to exactly one feed currency. The source price must actually be in that currency; never convert or infer from a locale. Existing seven display definitions are preserved. Other symbols are ISO codes for unambiguous display.

Source: Unicode CLDR 49 supplemental currencyData and English currency names; current tender entries as of 2026-12-23; canonical country IDs from Pretio location v2. Source blobs:
- https://github.com/unicode-org/cldr-json/blob/main/cldr-json/cldr-core/supplemental/currencyData.json (3f66e0733c578ddea370fdcd2829263f31b40dfc)
- https://github.com/unicode-org/cldr-json/blob/main/cldr-json/cldr-numbers-full/main/en/currencies.json (278b16c8005fff6e83405df1a2c6668925716133)
- Unicode License V3 in UNICODE-CURRENCY-LICENSE.txt.
- Namibia's national dollar NAD selected for verified NAD offers; Bank of Namibia confirms NAD and ZAR are legal tender: https://www.bon.com.na/Informations/FAQ/Roles-of-the-Bank.aspx

242 of 249 directory markets are mapped, including all 26 active catalog markets on 23 Dec. AQ has no current tender entry. BT, HT, LS, PA, PS and ZW have multiple current tender codes and await source-specific currency decisions (do not infer a currency or publish an offer under the wrong currency). Before adding a new market highlight, add/verify its official mapping first. Keep legacy endpoints unchanged and coordinate the new reader contract before enabling global highlights.
