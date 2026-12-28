"""
Production Surveillance Dashboard -- ETL & Star Schema Builder
Equinor Volve Field Dataset

Reads raw Parquet files, builds a star schema (Dim_Well, Dim_Date,
Fact_DailyProduction), engineers KPIs, and flags production exceptions.

Usage:
    python 01_etl_star_schema.py

Input:  data/raw/wells.parquet, data/raw/daily_production.parquet
Output: output/pbi_fact_daily.csv, output/pbi_dim_well.csv,
        output/pbi_dim_date.csv, output/pbi_exception_summary.csv
"""

import pandas as pd
import numpy as np
import os

# ================================================================
# CONFIG
# ================================================================
RAW_DIR = os.path.join(os.path.dirname(__file__), '..', 'data', 'raw')
OUTPUT_DIR = os.path.join(os.path.dirname(__file__), '..', 'output')
os.makedirs(OUTPUT_DIR, exist_ok=True)

# Unit conversions
SM3_TO_BBL = 6.29
SM3_TO_MSCF = 35.3147 / 1000

# Exception thresholds
OIL_DEFERMENT_PCT = -15       # % below 14-day rolling average
OIL_DEFERMENT_WINDOW = 14     # days
OIL_MIN_ONSTREAM = 20         # hours -- filters out planned shutdowns

WATER_BREAKTHROUGH_PP = 5     # percentage points above 14-day avg
WATER_BREAKTHROUGH_WINDOW = 14

GAS_CONING_PCT = 20           # % above 30-day rolling average
GAS_CONING_WINDOW = 30

# Severity weights
SEVERITY_OIL = 1.0
SEVERITY_WATER = 2.0          # harder to remediate
SEVERITY_GAS = 0.5


def load_raw_data():
    """Load raw Parquet files."""
    wells = pd.read_parquet(os.path.join(RAW_DIR, 'wells.parquet'))
    daily = pd.read_parquet(os.path.join(RAW_DIR, 'daily_production.parquet'))
    return wells, daily


def build_dim_well(wells_raw, daily_raw):
    """Build the well dimension table with cumulative stats."""
    # Filter to wells that appear in daily data
    prod_codes = daily_raw['npd_wellbore_code'].unique()
    dim = wells_raw[wells_raw['npd_wellbore_code'].isin(prod_codes)].copy()

    # Primary well type from daily data
    well_types = daily_raw.groupby('npd_wellbore_code')['well_type'].agg(
        lambda x: x.mode().iloc[0]
    ).reset_index()
    well_types.columns = ['npd_wellbore_code', 'Well_Type']
    dim = dim.merge(well_types, on='npd_wellbore_code', how='left')

    dim = dim[['npd_wellbore_code', 'wellbore_name', 'npd_field_name',
               'npd_facility_name', 'purpose', 'completion_year', 'Well_Type']].copy()
    dim.rename(columns={
        'npd_wellbore_code': 'Well_ID',
        'wellbore_name': 'Well_Name',
        'npd_field_name': 'Field',
        'npd_facility_name': 'Facility',
        'completion_year': 'Completion_Year'
    }, inplace=True)
    dim['Well_Type_Label'] = dim['Well_Type'].map({'OP': 'Producer', 'WI': 'Injector'})

    # First/last production dates
    first = daily_raw.groupby('npd_wellbore_code')['date'].min().reset_index()
    first.columns = ['Well_ID', 'First_Production_Date']
    last = daily_raw.groupby('npd_wellbore_code')['date'].max().reset_index()
    last.columns = ['Well_ID', 'Last_Production_Date']
    dim = dim.merge(first, on='Well_ID').merge(last, on='Well_ID')

    # Cumulative, peak, and target oil rates (producers only)
    op = daily_raw[daily_raw['well_type'] == 'OP']
    for stat_name, agg_func in [('Cum_Oil_Sm3', 'sum'), ('Peak_Oil_Sm3', 'max')]:
        s = op.groupby('npd_wellbore_code')['oil_volume'].agg(agg_func).reset_index()
        s.columns = ['Well_ID', stat_name]
        s[stat_name.replace('Sm3', 'bbl')] = s[stat_name] * SM3_TO_BBL
        dim = dim.merge(s, on='Well_ID', how='left')

    # Target = 80th percentile of non-zero oil days
    target = op[op['oil_volume'] > 0].groupby('npd_wellbore_code')['oil_volume'].quantile(0.8).reset_index()
    target.columns = ['Well_ID', 'Target_Oil_Sm3']
    target['Target_Oil_bbl'] = target['Target_Oil_Sm3'] * SM3_TO_BBL
    dim = dim.merge(target, on='Well_ID', how='left')

    return dim


def build_dim_date(daily_raw):
    """Build a standard calendar dimension."""
    dates = pd.date_range(daily_raw['date'].min(), daily_raw['date'].max(), freq='D')
    dim = pd.DataFrame({'Date': dates})
    dim['Year'] = dim['Date'].dt.year
    dim['Month'] = dim['Date'].dt.month
    dim['Month_Name'] = dim['Date'].dt.strftime('%b')
    dim['Quarter'] = dim['Date'].dt.quarter
    dim['Day_of_Week'] = dim['Date'].dt.day_name()
    dim['Week_Number'] = dim['Date'].dt.isocalendar().week.astype(int)
    dim['Year_Month'] = dim['Date'].dt.strftime('%Y-%m')
    return dim


def build_fact_table(daily_raw):
    """Build the fact table with unit conversions and KPIs."""
    fact = daily_raw.copy()
    fact.rename(columns={
        'npd_wellbore_code': 'Well_ID',
        'date': 'Date',
        'oil_volume': 'Oil_Sm3',
        'gas_volume': 'Gas_Sm3',
        'water_volume': 'Water_Sm3',
        'water_injection_volume': 'Water_Inj_Sm3',
        'on_stream_hours': 'OnStream_Hours',
        'avg_wellhead_pressure': 'WHP',
        'avg_downhole_pressure': 'DHP',
        'avg_choke_size_percent': 'Choke_Pct',
        'avg_annulus_pressure': 'Annulus_Pressure',
        'avg_wellhead_temperature': 'WHT',
        'avg_downhole_temperature': 'DHT',
    }, inplace=True)

    # Unit conversions
    fact['Oil_Rate_bbl'] = fact['Oil_Sm3'] * SM3_TO_BBL
    fact['Gas_Rate_Mscf'] = fact['Gas_Sm3'] * SM3_TO_MSCF
    fact['Water_Rate_bbl'] = fact['Water_Sm3'] * SM3_TO_BBL
    fact['Water_Inj_bbl'] = fact['Water_Inj_Sm3'] * SM3_TO_BBL

    # KPIs
    fact['GOR'] = np.where(fact['Oil_Sm3'] > 0, fact['Gas_Sm3'] / fact['Oil_Sm3'], np.nan)
    total_liquid = fact['Water_Sm3'] + fact['Oil_Sm3']
    fact['Water_Cut_pct'] = np.where(total_liquid > 0, fact['Water_Sm3'] / total_liquid * 100, np.nan)
    fact['Prod_Efficiency_pct'] = fact['OnStream_Hours'] / 24.0 * 100
    fact['Oil_Rate_per_hour'] = np.where(
        fact['OnStream_Hours'] > 0, fact['Oil_Sm3'] / fact['OnStream_Hours'], np.nan
    )
    return fact


def flag_exceptions(fact):
    """Apply rolling-average exception detection to producer wells."""
    producers = fact[fact['well_type'] == 'OP'].copy()
    producers = producers.sort_values(['Well_ID', 'Date']).reset_index(drop=True)

    all_flagged = []
    for _, group in producers.groupby('Well_ID'):
        g = group.copy()

        # Rolling averages (shifted so current day is excluded)
        g['Oil_14d_Avg'] = g['Oil_Sm3'].shift(1).rolling(OIL_DEFERMENT_WINDOW, min_periods=7).mean()
        g['GOR_30d_Avg'] = g['GOR'].shift(1).rolling(GAS_CONING_WINDOW, min_periods=14).mean()
        g['WC_14d_Avg'] = g['Water_Cut_pct'].shift(1).rolling(WATER_BREAKTHROUGH_WINDOW, min_periods=7).mean()

        # Percent/point changes
        g['Oil_Change_pct'] = np.where(
            g['Oil_14d_Avg'] > 0,
            ((g['Oil_Sm3'] - g['Oil_14d_Avg']) / g['Oil_14d_Avg']) * 100, np.nan
        )
        g['WC_Change'] = g['Water_Cut_pct'] - g['WC_14d_Avg']
        g['GOR_Change_pct'] = np.where(
            g['GOR_30d_Avg'] > 0,
            ((g['GOR'] - g['GOR_30d_Avg']) / g['GOR_30d_Avg']) * 100, np.nan
        )

        # Flags
        g['Flag_Oil_Deferment'] = (g['Oil_Change_pct'] < OIL_DEFERMENT_PCT) & (g['OnStream_Hours'] > OIL_MIN_ONSTREAM)
        g['Flag_Water_Breakthrough'] = g['WC_Change'] > WATER_BREAKTHROUGH_PP
        g['Flag_Gas_Breakthrough'] = g['GOR_Change_pct'] > GAS_CONING_PCT
        g['Has_Exception'] = g['Flag_Oil_Deferment'] | g['Flag_Water_Breakthrough'] | g['Flag_Gas_Breakthrough']

        all_flagged.append(g)

    flagged = pd.concat(all_flagged, ignore_index=True)

    # Merge flags back into full fact table
    flag_cols = ['Well_ID', 'Date', 'Oil_14d_Avg', 'GOR_30d_Avg', 'WC_14d_Avg',
                 'Oil_Change_pct', 'WC_Change', 'GOR_Change_pct',
                 'Flag_Oil_Deferment', 'Flag_Water_Breakthrough', 'Flag_Gas_Breakthrough',
                 'Has_Exception']
    fact = fact.merge(flagged[flag_cols], on=['Well_ID', 'Date'], how='left')

    for col in ['Flag_Oil_Deferment', 'Flag_Water_Breakthrough', 'Flag_Gas_Breakthrough', 'Has_Exception']:
        fact[col] = fact[col].fillna(False)

    return fact, flagged


def score_severity(flagged_producers):
    """Score exception severity and create the exception summary table."""
    exc = flagged_producers[flagged_producers['Has_Exception'] == True].copy()

    # Severity score
    exc['Severity_Score'] = 0.0
    exc.loc[exc['Flag_Oil_Deferment'], 'Severity_Score'] += (
        exc.loc[exc['Flag_Oil_Deferment'], 'Oil_Change_pct'].abs() - 15
    ).clip(lower=0) * SEVERITY_OIL

    exc.loc[exc['Flag_Water_Breakthrough'], 'Severity_Score'] += (
        exc.loc[exc['Flag_Water_Breakthrough'], 'WC_Change'] - 5
    ).clip(lower=0) * SEVERITY_WATER

    exc.loc[exc['Flag_Gas_Breakthrough'], 'Severity_Score'] += (
        exc.loc[exc['Flag_Gas_Breakthrough'], 'GOR_Change_pct'] - 20
    ).clip(lower=0) * SEVERITY_GAS

    # Label
    def label(row):
        flags = []
        if row['Flag_Oil_Deferment']: flags.append('Oil Deferment')
        if row['Flag_Water_Breakthrough']: flags.append('Water Breakthrough')
        if row['Flag_Gas_Breakthrough']: flags.append('Gas Coning')
        return ' | '.join(flags) if flags else 'None'

    exc['Exception_Type'] = exc.apply(label, axis=1)
    exc['Oil_Lost_bbl'] = np.where(
        exc['Oil_14d_Avg'] > exc['Oil_Sm3'],
        (exc['Oil_14d_Avg'] - exc['Oil_Sm3']) * SM3_TO_BBL, 0
    )
    return exc


def main():
    print("Loading raw data...")
    wells_raw, daily_raw = load_raw_data()

    print("Building Dim_Well...")
    dim_well = build_dim_well(wells_raw, daily_raw)

    print("Building Dim_Date...")
    dim_date = build_dim_date(daily_raw)

    print("Building Fact_DailyProduction...")
    fact = build_fact_table(daily_raw)

    print("Flagging exceptions...")
    fact, flagged = flag_exceptions(fact)

    print("Scoring severity...")
    exceptions = score_severity(flagged)

    # Save
    print("Saving Power BI CSVs...")
    fact['Date'] = fact['Date'].dt.strftime('%Y-%m-%d')
    fact.to_csv(os.path.join(OUTPUT_DIR, 'pbi_fact_daily.csv'), index=False)
    dim_well.to_csv(os.path.join(OUTPUT_DIR, 'pbi_dim_well.csv'), index=False)
    dim_date.to_csv(os.path.join(OUTPUT_DIR, 'pbi_dim_date.csv'), index=False)

    exceptions['Date'] = exceptions['Date'].dt.strftime('%Y-%m-%d')
    exc_cols = ['Date', 'Well_ID', 'Oil_Sm3', 'Oil_Rate_bbl', 'Gas_Sm3', 'Water_Sm3',
                'OnStream_Hours', 'WHP', 'Choke_Pct', 'GOR', 'Water_Cut_pct',
                'Prod_Efficiency_pct', 'Oil_14d_Avg', 'GOR_30d_Avg', 'WC_14d_Avg',
                'Oil_Change_pct', 'WC_Change', 'GOR_Change_pct',
                'Flag_Oil_Deferment', 'Flag_Water_Breakthrough', 'Flag_Gas_Breakthrough',
                'Exception_Type', 'Severity_Score', 'Oil_Lost_bbl']
    exceptions[exc_cols].to_csv(os.path.join(OUTPUT_DIR, 'pbi_exception_summary.csv'), index=False)

    print(f"\nDone. {len(fact):,} fact rows, {len(exceptions):,} exceptions flagged.")


if __name__ == '__main__':
    main()
