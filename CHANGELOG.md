# Changelog

All notable changes to this project are documented here. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project follows [Semantic Versioning](https://semver.org/).

## [0.2.0] - 2026-12-31

### Added

- Import date-dependent HS tariffs from CSV, TSV and Excel files with `--tariff-file`.
- Calculate orders as separate parcels using `--parcels`.
- Remove partially refunded items before dispatch using `--refunds`.

### Fixed

- Accept percentage signs in manual tariff duty rates during calculation, consistent with validation.

## [0.1.0] - 2026-12-31

### Added

- Offline estimates of EU customs duty, Union handling fees and import VAT from Shopify order exports or a single quick order.
- IOSS eligibility checks and DDP/DDU collection estimates.
- Country summaries, Markdown, CSV and JSON output.
- Rate table with sources, user overrides and checkout price-band tables.
