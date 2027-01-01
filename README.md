# eu-landed-cost

An offline command-line calculator for small merchants outside the EU, especially US Shopify stores, shipping consumer orders to EU customers. It estimates customs duty, the EU handling fee and import VAT for each order, shows whether the order qualifies for IOSS, and tells you how much to collect before buying a shipping label.

No account, API key or network connection is needed. Order files stay on your computer.

> **Estimate only; not tax, customs or legal advice.** Customs authorities and carriers determine the final amounts. The bundled rules were checked on **31 December 2026**.

## Why use it

In the r/shopify thread [If you ship to Europe, how are you dealing with prepaid duties?](https://www.reddit.com/r/shopify/comments/1ywnji6/if_you_ship_to_europe_how_are_you_dealing_with/), a US shop owner asked who pays under DDP and DDU and how to make sure the customer pays import fees before a label is bought. This tool answers the calculation part using the order CSV that Shopify already exports.

- **DDP (Delivered Duty Paid):** you collect the estimated import charges at checkout and pay them through your carrier or customs representative. The customer receives the parcel without a surprise bill.
- **DDU (Delivered Duty Unpaid):** this is the older term; the current Incoterms equivalent is DAP. The customer is billed import charges on delivery, often with an additional carrier clearance fee. If you use IOSS, you still collect VAT at checkout for eligible orders.
- **IOSS (Import One Stop Shop):** lets a registered seller collect destination-country VAT at checkout and report eligible consumer imports through one EU registration. IOSS covers VAT; it does not remove customs duty or the handling fee.

A practical workflow: estimate an order, collect the recommended amount at checkout (or through a Shopify invoice or draft order), confirm payment, then buy a DDP label and confirm the shipping terms with your carrier. This tool does not charge customers or change your Shopify settings.

## Install

Requires Python 3.9 or later. No third-party runtime dependencies.

```bash
pip install git+https://github.com/camdenbentley/eu-landed-cost
```

From a local checkout:

```bash
pip install .
# Or run without installing:
PYTHONPATH=src python3 -m eu_landed_cost --help
```

## Usage

The exchange rates and product duty rates in the examples are **illustrative**. Use your own exchange rate and look up actual duty rates in [TARIC](https://ec.europa.eu/taxation_customs/dds2/taric/taric_consultation.jsp). The examples set `--date` so their output stays reproducible; without it, today's date is used.

### Quick estimate

```bash
eu-landed-cost --country DE --value 89 --items 3 --shipping 15 --date 2026-12-31
```

```text
# EU landed cost estimate

All amounts in EUR unless noted. Rate data: 2026-12-31.

## Order quick

|  | Amount / result |
| --- | --- |
| Destination | Germany (DE) |
| Rules date | 2026-12-31 |
| Goods | €89.00 |
| Shipping | €15.00 |
| Customs items | 3 |
| IOSS eligible | yes (eligible consumer shipment) |
| Customs duty | €9.00 (flat) |
| Union handling fee | €6.00 |
| VAT base | €119.00 |
| VAT | €22.61 |
| Total import charges | €37.61 |
| Total landed cost | €141.61 |
| Collect at checkout | €37.61 |

DDP: collect the recommended amount before buying the label and arrange DDP clearance with your carrier. You are responsible for paying import charges.

Estimate only; not tax, customs or legal advice. Confirm amounts with your carrier or customs adviser.
```

In quick mode, `--items` is the number of **distinct customs categories**, not the number of physical units. Five identical T-shirts are one customs item. `--value` is the total price of all goods after discounts.

### Shopify orders

Export orders from Shopify admin under **Orders → Export**. Then run:

```bash
eu-landed-cost calc examples/orders.csv --products examples/products.csv --exchange-file examples/exchange.json --date 2026-12-31
```

```text
# EU landed cost estimate

All amounts in EUR unless noted. Rate data: 2026-12-31.

## Orders

| Order | Country | Goods | Customs items | IOSS eligible | Duty | Handling | VAT | Landed cost | Collect now |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| #2001 | DE | 76.50 | 2 | yes | 6.00 | 4.00 | 19.00 | 119.00 | 29.00 |
| #2002 | FR | 207.00 | 2 | no | 27.00 | 4.00 | 51.20 | 307.20 | 82.20 |
| #2003 | IE | 90.00 | 1 | yes | 3.00 | 2.00 | 24.33 | 130.13 | 29.33 |
| #2005 | NL | 39.00 | 1 | yes | 3.00 | 2.00 | 10.92 | 62.92 | 15.92 |

## DDP / DDU

- **#2001, #2002, #2003, #2005**: DDP: collect the recommended amount before buying the label and arrange DDP clearance with your carrier. You are responsible for paying import charges.

## Summary by country

| Country | Orders | Incomplete | IOSS eligible | Goods | Duty | Handling | VAT | Landed cost | Collect now |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DE | 1 | 0 | 1 | 76.50 | 6.00 | 4.00 | 19.00 | 119.00 | 29.00 |
| FR | 1 | 0 | 0 | 207.00 | 27.00 | 4.00 | 51.20 | 307.20 | 82.20 |
| IE | 1 | 0 | 1 | 90.00 | 3.00 | 2.00 | 24.33 | 130.13 | 29.33 |
| NL | 1 | 0 | 1 | 39.00 | 3.00 | 2.00 | 10.92 | 62.92 | 15.92 |
| Total | 4 | 0 | 3 | 412.50 | 39.00 | 12.00 | 105.45 | 619.25 | 156.45 |

Skipped orders: 1 non-EU destination.

Estimate only; not tax, customs or legal advice. Confirm amounts with your carrier or customs adviser.
```

Export a spreadsheet-friendly report or compare DDU:

```bash
eu-landed-cost calc examples/orders.csv --products examples/products.csv \
  --eur-rate USD=0.90 --ioss --format csv --output duties.csv

eu-landed-cost --country FR --value 80 --currency USD --eur-rate 0.90 --mode ddu

eu-landed-cost calc examples/orders.csv --products examples/products.csv \
  --exchange-file examples/exchange.json --summary --format json
```

The `calc` subcommand is optional: `eu-landed-cost orders.csv` also works. Use `-` to read a CSV from standard input.

### Checkout price bands

```bash
eu-landed-cost checkout-table --countries DE,FR --bands 50,150,250 --shipping 10 --duty-rate 12 --date 2026-12-31
```

```text
# Checkout price-band estimates

Rules date: 2026-12-31. Shipping: EUR 10.00. Each band is calculated at its upper limit. Mode: DDP.

| Country | Goods (EUR) | VAT rate | IOSS eligible | Duty € | Handling € | VAT € | Collect € | Collect EUR |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DE | 0.00–50.00 | 19% | yes | 3.00 | 2.00 | 12.35 | 17.35 | 17.35 |
| DE | 50.01–150.00 | 19% | yes | 3.00 | 2.00 | 31.35 | 36.35 | 36.35 |
| DE | 150.01–250.00 | 19% | no | 31.20 | 2.00 | 55.71 | 88.91 | 88.91 |
| FR | 0.00–50.00 | 20% | yes | 3.00 | 2.00 | 13.00 | 18.00 | 18.00 |
| FR | 50.01–150.00 | 20% | yes | 3.00 | 2.00 | 33.00 | 38.00 | 38.00 |
| FR | 150.01–250.00 | 20% | no | 31.20 | 2.00 | 58.64 | 91.84 | 91.84 |

Add these amounts to your normal shipping charge only if you want the customer to prepay import charges. Orders outside these price bands need separate handling.

Estimate only; not tax, customs or legal advice. Confirm amounts with your carrier or customs adviser.
```

Each row is calculated at the **upper end** of its price band, so it covers the largest order in that band. Bands are automatically split at the €150 threshold. Omit `--countries` to generate a table for all 27 member states. These are manually entered reference amounts, not a Shopify import file. Add the collection amount to your shipping charge for that price range, and make sure Shopify's price conditions refer to the same goods value (after discounts). Increase `--items` if orders commonly contain several different product categories.

### Rates and overrides

```bash
eu-landed-cost rates
eu-landed-cost rates --format csv
eu-landed-cost rates --export --output my-rates.json
```

Pass your own JSON file with `--rates-file`. Objects are merged into the bundled data; lists are replaced entirely. For example, change one country's VAT and add HS-based tariffs:

```json
{
  "countries": {
    "DE": {"standard_vat": 19}
  },
  "tariffs": [
    {"hs_code": "6109", "origin": "*", "duty_rate": 10, "source": "Illustrative only; replace with TARIC"}
  ]
}
```

See [examples/overrides.json](examples/overrides.json). To change customs rules, export the full file, edit `periods`, and pass that file back with `--rates-file`. Each period starts on `from` and ends before `until`. Unknown override fields are rejected so typing mistakes don't go unnoticed.

### Import tariff tables

Use `--tariff-file` to apply a downloaded or prepared tariff table without converting it to JSON:

```bash
eu-landed-cost --country FR --value 200 --hs-code 6109.10 --origin US \
  --tariff-file examples/tariffs.csv --date 2026-12-31

eu-landed-cost checkout-table --countries DE --hs-code 4202 \
  --tariff-file examples/tariffs.csv --date 2026-12-31
```

Repeat the option to combine several files. Supported formats are comma- or semicolon-separated CSV, tab-separated TSV, and the first worksheet of an `.xlsx` workbook. Save older `.xls` files as CSV or `.xlsx` first. All rates in the example are illustrative.

| Field | Required | Accepted columns |
|---|---|---|
| Classification | yes | `hs_code`, `Goods code`, `Commodity code`, `TARIC code`, `CN code` |
| Duty | yes | `duty_rate`, `Duty`, `Duty expression`, `Third country duty` |
| Origin | no | `origin`, `country_of_origin`, `Geographical area`; blank, `*`, `1011` and `ERGA OMNES` mean any origin |
| Validity | no | `valid_from` / `Start date` and `valid_to` / `End date`; both dates are inclusive |
| Measure | no | `measure_type` / `Measure type`; only third-country duties (103) are imported |

The header must appear within the first ten non-empty rows. Dates can be ISO dates or day-first dates such as `31-12-2026`. Store HS codes as text to preserve leading zeros. Codes are matched exactly as prefixes, as with manual tariffs: shorten a generic code such as `6109000000` to `6109` if you want it to apply to products classified with fewer digits.

Product-level duty rates still take priority. Otherwise the longest matching HS prefix wins, followed by an exact origin. If a manual tariff in `--rates-file` and an imported tariff match equally specifically, the manual tariff wins. Expired and future entries are ignored for the calculation date.

Preferential, quota-based and other non-103 measures are not automatically applied; neither are geographical groups other than the global third-country group. A summary warns about skipped rows. Anti-dumping and other additional duties must still be added separately. If an applicable third-country duty is specific (for example, EUR per kilogram), compound, conditional or missing, the affected normal-duty estimate is marked incomplete unless you provide a higher-priority override. `--default-duty-rate` does not replace such an unsupported duty. Identical duplicate rows are ignored; conflicting overlapping rows are errors.

## Split orders into parcels

Use `--parcels` when an order will actually be shipped as several consignments:

```bash
eu-landed-cost calc examples/orders.csv --products examples/products.csv --exchange-file examples/exchange.json --date 2026-12-31 --parcels examples/parcels.csv
```

The packing plan is a CSV with `order`, `parcel`, `sku` and `quantity` columns. See [examples/parcels.csv](examples/parcels.csv). Every remaining physical unit of a listed order must be assigned exactly once. Orders that do not appear in the packing plan remain single parcels. For items without a SKU, or to distinguish repeated SKU lines, use `line` instead of `sku`: `line` is the 1-based position among the order's physical items, excluding digital and zero-quantity lines. If both are given, they must match.

Optional parcel columns:

- `shipping` and `insurance`: actual charge for that parcel, in the order currency. Give the value on one row for each parcel. If omitted for the whole order, the order's charge is distributed by goods value (or by quantity if all goods are free). If supplied, provide it for every parcel, using `0` where appropriate.
- `date`: import date for that parcel, overriding `--date` or `--use-order-date`.

Discounts and recorded taxes are divided proportionally. Each parcel gets its own €150 threshold, IOSS check, customs items and `--carrier-fee`. Results are named `order / parcel`, and JSON and CSV include `parent_order` and `parcel`. Country summaries count each split parcel as a separate consignment.

Use only the packing plan you will actually ship. Artificially splitting a consignment to stay below customs thresholds is not permitted; confirm questionable shipments with your carrier.

## Remove items refunded before dispatch

Shopify's `Refunded Amount` does not identify which items were removed, so by default a partially refunded order is calculated from its original lines and a warning is shown. Provide the removed quantities with `--refunds`:

```bash
eu-landed-cost calc examples/orders.csv --products examples/products.csv --exchange-file examples/exchange.json --date 2026-12-31 --refunds examples/refunds.csv
```

The CSV requires `order` and `quantity`, plus `sku` or `line`. Line numbers and SKU matching work as described above for packing plans. See [examples/refunds.csv](examples/refunds.csv). Multiple rows are cumulative, and removing more units than were ordered is an error.

- The discounted value of each line is reduced proportionally. The customs threshold, IOSS eligibility, duty, handling fee and VAT are recalculated for the remaining goods.
- Shipping and insurance are retained. Use optional `shipping_refund` and `insurance_refund` columns to subtract amounts in the order currency; values across rows for the same order are added together. These amounts are applied after `--shipping` and `--insurance` overrides.
- Tax recorded by Shopify is reduced in proportion to the remaining goods value. If Shopify recorded a different remaining tax amount, check the deduction before collecting payment.
- An order with no remaining physical units is skipped. Orders absent from the refund file are unchanged.
- Refunds are applied before `--parcels`, so packing plans must assign only the remaining units. With both options, `line` in the refund file refers to the original physical lines, while `line` in the packing plan refers to the lines remaining after refunds. Prefer `sku` when combining these files.
- JSON and CSV reports include `refunded_units` for adjusted orders. For a split order, this is the number removed from the whole original order.

This option is for units removed before dispatch. It does not estimate customs repayment or VAT refunds for goods returned after import.

## Input files

### Orders

See [examples/orders.csv](examples/orders.csv). Required columns:

| Column | Meaning |
|---|---|
| `Name` | Shopify order name; repeated on each additional line item |
| `Shipping Country` | EU country code or English country name |
| `Lineitem quantity` | Number of units |
| `Lineitem price` | Unit price |

Optional columns: `Lineitem sku`, `Lineitem name`, `Shipping`, `Currency`, `Lineitem discount`, `Discount Amount`, `Lineitem requires shipping`, `Financial Status`, `Cancelled at`, `Refunded Amount`, `Taxes`, `Taxes Included` and `Created at`.

- Order-level fields such as shipping are read once per order.
- Line discounts are deducted from goods. If the order-level `Discount Amount` is larger than the sum of line discounts, the difference is distributed across the physical lines in proportion to their value.
- Non-EU orders, cancelled or voided orders, fully refunded orders and digital lines marked `Lineitem requires shipping = false` are skipped. Partially refunded orders are calculated using the original lines, with a warning, unless you specify removed items with `--refunds`.
- Use the currency and amounts from the same export. The tool reads Shopify's `Currency` column; it does not read presentment-currency amounts.
- UTF-8 files, including those with a byte-order mark, are supported. Use a decimal point. Semicolon-separated files are also accepted.

### Currency conversion

Every exchange rate is **EUR per one unit of the other currency**. If 1 USD = 0.90 EUR, use `--eur-rate USD=0.90` or `--eur-rate 0.90`. Repeat named rates for several currencies, or pass `--exchange-file` with [examples/exchange.json](examples/exchange.json). Command-line rates override the exchange file. EUR amounts never need a rate. Customs authorities use official customs exchange rates, which can differ from yours, particularly for orders close to €150.

### Products

An optional product CSV maps SKUs to customs information. See [examples/products.csv](examples/products.csv).

| Column | Meaning |
|---|---|
| `sku` | Required; must match the order SKU exactly |
| `hs_code` | 4, 6, 8 or 10 digits; dots and spaces allowed |
| `country_of_origin` | Two-letter country code |
| `customs_value` | Optional declared value **per unit**, excluding VAT. Replaces the discounted selling price for the threshold and duty. If it is lower than the selling price, VAT uses the selling price. |
| `currency` | Currency of `customs_value`; defaults to the order currency |
| `duty_rate` | Percentage duty, e.g. `12` or `12%`, used when normal tariffs apply |
| `vat_rate` | Optional VAT override: `DE:7;FR:5.5` for specific destinations, or a single number for all destinations |
| `excise` | `true` for excise goods; makes the order ineligible for IOSS |
| `preferential` | `true` to use a preferential duty rate instead of the flat low-value duty when IOSS is not used |

Shopify product exports with `Variant SKU`, `Variant Harmonized System Code` and country-of-origin columns can also be used. SKU and HS codes should be stored as text to preserve leading zeros.

## Calculation rules

| Period | Goods with intrinsic value up to €150 | Union handling fee |
|---|---|---|
| 1 July 2021 – 30 June 2026 | Generally exempt from customs duty in this historical estimate | None |
| 1 July 2026 – 31 October 2026 | €3 per customs item | None |
| 1 November 2026 – 30 June 2028 | €3 per customs item | €2 per customs item, at any order value |
| From 1 July 2028, as scheduled | Normal tariff rates | €2 per customs item, based on the last recorded rate |

Above €150, normal percentage duty applies in every period.

**Intrinsic value.** This is the price of the goods after discounts, excluding separately stated shipping, insurance and taxes. The €150 limit is inclusive.

**Flat duty.** The former low-value customs duty exemption ended on 1 July 2026. Council Regulation (EU) 2026/382 sets the temporary €3 duty from 1 July 2026 until 1 July 2028, when normal tariffs are scheduled to apply. The temporary measure can be extended if the EU Customs Data Hub is not ready. The Commission describes the duty as applying to all low-value B2C distance sales regardless of whether IOSS, special arrangements or standard import VAT is used.

**Counting customs items.** The Commission defines an item as goods in one consignment sharing the same tariff classification, description and, where applicable, origin. In practice, the duty is charged per declaration line. By default, this tool groups by the first 6 HS digits (**H7**). Use `--declaration H6` for 8 digits or `H1` for 10 digits. Different countries of origin are kept separate, which can produce a higher estimate where a carrier combines origins. Without HS codes, each distinct SKU counts as a separate item and the tool warns you.

**Handling fee.** Commission Delegated Regulation (EU) 2026/2152 sets a separate €2 Union handling fee per item for distance-sale imports from **1 November 2026**. It is no longer just a proposal. It also applies to consignments above €150 and has no scheduled end date. The tool counts handling-fee items with the same grouping as the flat duty.

**Normal duty.** The duty rate comes from, in order: the product's `duty_rate`, the longest matching HS prefix in your tariff list (an exact origin wins over `*` for the same prefix), then `--default-duty-rate`. During the flat-duty period, low-value goods use the flat duty even if a product has a percentage duty rate, except for preferential goods. If a required rate is missing, the order is marked incomplete and its totals are withheld rather than treated as zero. The bundled data contains no HS-specific tariff rates.

**VAT.** The destination country's standard rate applies to goods + shipping + insurance + customs duty + Union handling fee.

```text
VAT base = goods + shipping + insurance + duty + handling fee
VAT      = VAT base × destination VAT rate
Landed cost = goods + shipping + insurance + duty + handling fee + VAT + optional carrier fee
```

Under IOSS, if you absorb the duty and handling fee instead of charging them to the customer, those charges are excluded from the IOSS VAT base. Use `--ioss --absorb-customs` for that case. Mixed-rate orders distribute shipping and charges proportionally. Reduced rates are never applied automatically.

**IOSS eligibility.** IOSS is available for consumer goods dispatched from outside the EU in consignments with an intrinsic value of no more than €150, excluding excise goods. You need an IOSS registration; most US sellers register through an EU intermediary. The tool assumes B2C sales and goods shipped directly from outside the EU unless you specify otherwise.

**Taxes already charged.** By default, prices are treated as excluding VAT. If a Shopify order already records tax, the tool warns you. Use `--prices-include-vat` if the goods and shipping prices include VAT, or `--deduct-recorded-tax` to deduct the Shopify `Taxes` amount from the recommended collection. With VAT-inclusive prices, VAT is removed before applying the threshold.

**Rounding.** Monetary results are rounded to cents, half up. JSON amounts are strings to preserve exact decimal values. CSV reports keep each warning in a column; the CSV format does not add a footer.

## Uncertainties and limitations

- The original text of Council Regulation (EU) 2026/382 limited the flat €3 duty to IOSS imports and postal consignments. The Commission's later guidance says it applies to all low-value distance sales regardless of VAT scheme. This tool follows the later Commission guidance.
- Preferential trade agreements and customs union arrangements can exempt qualifying non-IOSS goods declared on H1 from the flat duty. The tool only models this when you mark a product as `preferential`.
- In November 2026 the Council agreed a position on removing the €150 IOSS threshold, planned for 1 July 2028 when the Customs Data Hub is operational. This tool retains the current IOSS threshold and warns for dates from 1 July 2028. Update the data when the final rules are confirmed.
- From 1 November 2026, product identifiers are also required on customs declarations for imported distance sales. This tool does not generate those declarations.
- Each order is treated as one parcel unless you provide `--parcels`. Combining separate orders into one parcel is not modeled.
- Only the 27 EU member states are supported. Northern Ireland, Switzerland, Norway and the UK are skipped. Regional and special territories, such as the Canary Islands and other areas outside the EU VAT area, are not modeled.
- Excise duties, specific duties charged per weight or volume, anti-dumping duties, national fees and carrier-specific charges are not calculated. Use `--carrier-fee` to add a known carrier fee in EUR; the tool does not add VAT to that fee.
- Percentage duty is calculated on goods plus all shipping and insurance. Customs value legally includes transport only up to the EU entry point. Use `--duty-excludes-shipping` if you want percentage duty calculated on goods alone. VAT continues to include shipping.
- VAT rates are a snapshot. Historical calculations select the customs rules for the chosen date but use the VAT rates stored in the data file.

The data file, [src/eu_landed_cost/data/rates.json](src/eu_landed_cost/data/rates.json), contains every rate, effective date and source URL.

### Sources

- [Your Europe: VAT rates applied in EU member countries](https://europa.eu/youreurope/business/taxation/vat/vat-rules-rates/index_en.htm) and [European Commission: VAT rates](https://taxation-customs.ec.europa.eu/taxation/vat/vat-rates_en)
- [Council Regulation (EU) 2026/382](https://eur-lex.europa.eu/eli/reg/2026/382/oj)
- [EU Council agreement, 12 December 2025](https://www.consilium.europa.eu/en/press/press-releases/2025/12/12/customs-council-agrees-to-levy-customs-duty-on-small-parcels-as-of-1-july-2026/)
- [European Commission guidance on the temporary flat duty](https://taxation-customs.ec.europa.eu/news/guidance-and-legal-text-temporary-flat-fee-low-value-imports-which-will-apply-until-1-july-2028-2026-06-08_en)
- [Access2Markets: definition of an item and declaration types](https://trade.ec.europa.eu/access-to-markets/en/news/eu-applies-eu3-customs-duty-item-low-value-e-commerce-consignments)
- [Commission Delegated Regulation (EU) 2026/2152 on the Union handling fee](https://eur-lex.europa.eu/eli/reg_del/2026/2152/oj)
- [VAT One Stop Shop: VAT treatment of the €3 duty and €2 handling fee](https://vat-one-stop-shop.ec.europa.eu/eur-3-customs-duty-vat-guidelines-2026-06-16_en)
- [VAT One Stop Shop: IOSS and cross-border e-commerce](https://vat-one-stop-shop.ec.europa.eu/index_en)
- [European Commission: planned removal of the IOSS threshold](https://taxation-customs.ec.europa.eu/news/commission-welcomes-council-agreement-removing-eur150-threshold-vat-import-one-stop-shop-2026-11-09_en)
- [European Commission: buying goods online from outside the EU](https://taxation-customs.ec.europa.eu/buying-goods-online-coming-non-european-union-country_en)

## Options

| Option | Commands | Description |
|---|---|---|
| `ORDERS.csv` | calc | Shopify orders export; use - for standard input |
| `--products` `FILE` | calc | SKU customs data CSV |
| `--parcels` `FILE` | calc | CSV packing plan to calculate an order as separate parcels |
| `--refunds` `FILE` | calc | CSV of item quantities removed before dispatch due to partial refunds |
| `--tariff-file` `FILE` | calc, checkout-table | import HS tariff rates from CSV, TSV or XLSX; repeatable |
| `--country` `COUNTRY` | calc | quick order: EU destination code or name |
| `--value` `VALUE` | calc | quick order: total goods value, after discounts |
| `--items` `ITEMS` | calc | quick order: number of distinct customs items/categories (default: 1) |
| `--shipping` `SHIPPING` | calc | quick order shipping; also overrides shipping if used with CSV |
| `--insurance` `INSURANCE` | calc | insurance per order, in the order currency |
| `--hs-code` `HS_CODE` | calc | quick order: HS code (requires --items 1) |
| `--origin` `ORIGIN` | calc | quick order: two-letter country of origin |
| `--excise` | calc | quick order contains excise goods |
| `--b2b` | calc | treat orders as business-to-business (not IOSS eligible) |
| `--declaration` `DECLARATION` | calc | customs declaration grouping: H7 = 6 digits (default), H6 = 8, H1 = 10 |
| `--prices-include-vat` | calc | goods and shipping prices already include destination VAT |
| `--deduct-recorded-tax` | calc | deduct tax recorded in Shopify's Taxes column from the amount to collect |
| `--use-order-date` | calc | use each order's creation date instead of today's import date |
| `--summary` | calc | output only the country summary |
| `--encoding` `ENCODING` | calc | CSV text encoding (default: utf-8-sig) |
| `--format` `FORMAT` | calc, rates, checkout-table | output format (default: markdown) |
| `-o`, `--output` `FILE` | calc, rates, checkout-table | write output to FILE instead of standard output |
| `--rates-file` `FILE` | calc, rates, checkout-table | JSON file merged over the bundled rates and rules |
| `--date` `YYYY-MM-DD` | calc, checkout-table | date of import; determines the rules used (default: today) |
| `--currency` `CODE` | calc, checkout-table | currency of input amounts; quick and checkout modes default to EUR |
| `--eur-rate` `[CODE=]RATE` | calc, checkout-table | EUR per one unit of input currency, e.g. USD=0.90; repeat for multiple currencies |
| `--exchange-file` `FILE` | calc, checkout-table | JSON exchange rates, e.g. {"USD": "0.90"}, in EUR per unit |
| `--mode` `MODE` | calc, checkout-table | ddp: collect import charges at checkout (default); ddu: customer pays at import |
| `--ioss` | calc, checkout-table | you are registered for IOSS; use it for eligible orders |
| `--absorb-customs` | calc, checkout-table | DDP only: absorb duty and handling fees and collect only VAT |
| `--default-duty-rate` `PERCENT` | calc, checkout-table | fallback percentage duty when no product or HS tariff rate exists, e.g. 12 |
| `--carrier-fee` `EUR` | calc, checkout-table | additional carrier clearance fee per order in EUR (no VAT added) |
| `--duty-excludes-shipping` | calc, checkout-table | calculate percentage duty on goods only; VAT still includes shipping |
| `--strict` | calc, checkout-table | write the report, then exit with status 3 if any estimate is incomplete |
| `--export` | rates | export the complete effective rules as JSON, suitable for editing |
| `--bands` `BANDS` | checkout-table | comma-separated upper limits of goods value bands |
| `--countries` `COUNTRIES` | checkout-table | comma-separated EU countries (default: all 27) |
| `--shipping` `SHIPPING` | checkout-table | shipping charge per order (default: 0) |
| `--items` `ITEMS` | checkout-table | number of distinct customs items to assume (default: 1) |
| `--duty-rate` `PERCENT` | checkout-table | duty percentage for consignments subject to normal tariffs |
| `--hs-code` `HS_CODE` | checkout-table | look up a tariff from --rates-file |
| `--origin` `ORIGIN` | checkout-table | two-letter country of origin for tariff lookup |

Exit status is `0` on success, `2` for invalid input, and `3` when `--strict` is set and an estimate is incomplete.

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Contributing

Issues and pull requests are welcome. If a tax or customs rule has changed, update `src/eu_landed_cost/data/rates.json`, include an official source URL and effective date, and add or update tests. Keep the tool compatible with Python 3.9 and free of runtime dependencies.

## License

[MIT](LICENSE), copyright (c) 2026 Camden Bentley.
