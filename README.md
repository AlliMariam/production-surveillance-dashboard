# Production Surveillance Dashboard

**A management-by-exception dashboard for daily well-level production monitoring, built on the Equinor Volve field dataset.**

## The Problem

Production engineers managing oil fields monitor dozens of wells daily. Without automated exception detection, underperforming wells get buried in spreadsheets and spotted too late, costing barrels and revenue. The standard industry approach is "management by exception": flag only the wells that deviate from expected behaviour, rank them by severity, and focus attention where it matters.

## What This Project Does

This project takes raw production data from a real North Sea oil field and builds a complete surveillance workflow:

1. **ETL pipeline** (Python/pandas) that ingests raw well data, builds a star schema, engineers production KPIs, and applies rolling-average exception detection
2. **Power BI dashboard** (2 pages) that surfaces the wells requiring attention, ranked by a weighted severity score

The dashboard answers one question: **"Which wells need attention right now, and how much production are they costing?"**

## Data Source

[Equinor Volve Field Dataset](https://www.equinor.com/energy/volve-data-sharing) -- a decommissioned North Sea oil field (2008-2016) whose 40,000+ files were released by Equinor for research and education.

- 7 wellbores: 5 oil producers, 2 water injectors
- 15,634 daily production records
- Full field life: 12 February 2008 to 17 September 2016

## Architecture

### Star Schema

```
pbi_fact_daily (15,634 rows x 33 columns)
   |-- Well_ID --> pbi_dim_well (7 rows x 16 columns)
   |-- Date    --> pbi_dim_date (3,380 rows x 8 columns)

pbi_exception_summary (533 rows x 24 columns)
   |-- Well_ID --> pbi_dim_well
```

### KPIs Engineered

| KPI | Formula | Why It Matters |
|-----|---------|----------------|
| Gas-Oil Ratio (GOR) | Gas (Sm3) / Oil (Sm3) | Rising GOR signals gas coning or gas cap breakthrough |
| Water Cut (%) | Water / (Water + Oil) x 100 | Rising water cut means water is breaking through to the wellbore |
| Production Efficiency (%) | On-stream hours / 24 x 100 | Separates genuine underperformance from planned shutdowns |
| Oil Rate per Hour | Oil (Sm3) / On-stream hours | Normalised rate that accounts for partial-day production |

### Exception Detection Engine

Rolling-average exception flags using shifted windows (current day excluded from the average to avoid look-ahead bias):

| Exception Type | Trigger | Rolling Window | Filter |
|----------------|---------|----------------|--------|
| Oil Deferment | >15% below rolling average | 14-day | On-stream hours > 20h |
| Water Breakthrough | >5 percentage points above rolling average | 14-day | -- |
| Gas Coning | >20% above rolling average | 30-day | -- |

The on-stream hours filter on oil deferment is critical: without it, every planned shutdown or maintenance day would trigger a false alert.

### Severity Scoring

Each exception receives a weighted severity score based on how far beyond the threshold it falls:

- **Oil Deferment**: (actual drop % - 15%) x 1.0
- **Water Breakthrough**: (actual change pp - 5pp) x 2.0 (weighted higher because water problems are harder and more expensive to remediate)
- **Gas Coning**: (actual spike % - 20%) x 0.5

## Results

- **533 exception events** flagged across 9,143 producer-days (5.8% exception rate)
- 314 oil deferment flags, 218 water breakthrough flags, 41 gas coning flags
- Top producer by cumulative output: F-12 (28.8M bbl)
- Highest severity well (Dec 2015 - Dec 2016 window): F-15D with a severity score of 135.33, driven by sustained oil deferment

## Dashboard Screenshots

> Add your own screenshots here: in Power BI, go to each page in Viewing mode, take a screenshot (Cmd+Shift+4 on Mac), save as `screenshots/page1_asset_overview.png` and `screenshots/page2_well_diagnostics.png`, and uncomment the lines below.

<!-- ![Page 1: Asset Surveillance Overview](screenshots/page1_asset_overview.png) -->
<!-- ![Page 2: Well Diagnostics](screenshots/page2_well_diagnostics.png) -->

### Page 1: Asset Surveillance Overview

The field-level view. KPI cards show total oil rate, average production efficiency, active exception count, and total oil deferred. A production trend chart shows the full field life with oil and water rates. An exception distribution donut shows the split between exception types. The "Wells Requiring Attention" table is sorted by severity score (highest first) with conditional formatting (green to red) so the worst performers are immediately visible.

### Page 2: Well Diagnostics

A drill-down page filtered by well. Shows the selected well's metadata (type, cumulative oil, production dates), then three trend charts: oil production vs 14-day rolling average (the gap between these lines is what triggers oil deferment flags), water cut trend, and GOR trend. An exception log table lists every flagged event for that well with its severity score.

## How to Reproduce

### Requirements

- Python 3.8+
- pandas, numpy
- Power BI (Desktop or online)

### Steps

1. Clone this repository
2. Place the Volve daily production and wellbore Parquet files in `data/raw/`
3. Run the ETL pipeline:
   ```bash
   python scripts/01_etl_star_schema.py
   ```
4. Import the four CSV files from `output/` into Power BI
5. Set up relationships:
   - `pbi_dim_well.Well_ID` (1) --> `pbi_fact_daily.Well_ID` (*)
   - `pbi_dim_date.Date` (1) --> `pbi_fact_daily.Date` (*)
   - `pbi_dim_well.Well_ID` (1) --> `pbi_exception_summary.Well_ID` (*)
6. Build the dashboard following the layout described above

## File Structure

```
volve-dashboard/
  scripts/
    01_etl_star_schema.py         # Full ETL pipeline (configurable thresholds)
  data/
    raw/                          # Volve Parquet files (not included; download from Equinor)
  output/
    pbi_fact_daily.csv            # Fact table: 15,634 rows x 33 columns
    pbi_dim_well.csv              # Well dimension: 7 rows x 16 columns
    pbi_dim_date.csv              # Date dimension: 3,380 rows x 8 columns
    pbi_exception_summary.csv     # Exception events: 533 rows x 24 columns
  README.md
```

## Unit Conversions

- 1 Sm3 oil = 6.29 barrels
- 1 Sm3 gas = 35.3147 scf = 0.0353147 Mscf

## Skills Demonstrated

- **Data Engineering**: Parquet ingestion, star schema design, reproducible ETL pipeline
- **Production Engineering Domain Knowledge**: GOR, Water Cut, Production Efficiency, on-stream hours filtering, exception-based surveillance
- **Analytics**: Rolling window calculations, automated exception detection, weighted severity scoring
- **Visualisation**: Power BI dashboard design following the management-by-exception pattern used in real operations centres
