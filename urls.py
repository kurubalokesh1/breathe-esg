"""
Parsers for each data source type.

SAP:    Flat file (pipe-delimited) simulating a SAP MM/FI export.
        SAP IDoc flat files use record type prefixes; we simulate the
        most common export shape: a BAPI_PO_GETDETAIL-style flat extract
        with German column headers (WERKS=plant, MENGE=quantity, MEINS=unit).

UTILITY: Green Button / portal CSV export.
        Most US utility portals export in this shape when you request
        interval data. Columns: start_time, end_time, value, unit.

TRAVEL: Concur-style expense/trip export CSV.
        Concur's standard trip export includes origin, destination,
        transport_type, traveler, trip_date, amount_usd.
        Distances are not given — we derive from IATA airport codes.
"""

import csv
import io
import json
from datetime import datetime, date
from typing import List, Dict, Tuple, Any

# ---------------------------------------------------------------------------
# Emission factors (kg CO2e per unit)
# Sources: IPCC AR6, UK DESNZ 2023 conversion factors
# ---------------------------------------------------------------------------
EMISSION_FACTORS = {
    # Fuel (kg CO2e per litre)
    'diesel_L': 2.68,
    'petrol_L': 2.31,
    'natural_gas_m3': 2.04,
    # Electricity (kg CO2e per kWh) - India grid average 2023
    'electricity_kWh': 0.716,
    # Travel
    'flight_km_economy': 0.255,   # kg CO2e per passenger-km, economy
    'flight_km_business': 0.612,  # kg CO2e per passenger-km, business class
    'hotel_night': 31.0,          # kg CO2e per room-night (average)
    'taxi_km': 0.21,
    'train_km': 0.041,
}

# Unit normalisation to litres (for fuel)
FUEL_UNIT_MAP = {
    'L': 1.0, 'LTR': 1.0, 'LITER': 1.0, 'LITRE': 1.0,
    'GAL': 3.785, 'GALLON': 3.785,
    'M3': 1000.0, 'CBM': 1000.0,
    'KG': 1.0,   # approximate for gas
}

# IATA route distance table (km, great-circle approximations)
# Top routes in India + common international
IATA_DISTANCES = {
    ('BOM', 'DEL'): 1148, ('DEL', 'BOM'): 1148,
    ('BOM', 'BLR'): 984,  ('BLR', 'BOM'): 984,
    ('DEL', 'BLR'): 1740, ('BLR', 'DEL'): 1740,
    ('DEL', 'HYD'): 1253, ('HYD', 'DEL'): 1253,
    ('BOM', 'HYD'): 711,  ('HYD', 'BOM'): 711,
    ('BLR', 'HYD'): 500,  ('HYD', 'BLR'): 500,
    ('DEL', 'MAA'): 1754, ('MAA', 'DEL'): 1754,
    ('BOM', 'MAA'): 1032, ('MAA', 'BOM'): 1032,
    ('DEL', 'CCU'): 1306, ('CCU', 'DEL'): 1306,
    ('BLR', 'MAA'): 284,  ('MAA', 'BLR'): 284,
    # International
    ('DEL', 'DXB'): 2194, ('DXB', 'DEL'): 2194,
    ('BOM', 'DXB'): 1929, ('DXB', 'BOM'): 1929,
    ('DEL', 'LHR'): 6713, ('LHR', 'DEL'): 6713,
    ('BOM', 'LHR'): 7189, ('LHR', 'BOM'): 7189,
    ('DEL', 'SIN'): 4152, ('SIN', 'DEL'): 4152,
    ('BOM', 'SIN'): 4355, ('SIN', 'BOM'): 4355,
    ('DEL', 'JFK'): 11737, ('JFK', 'DEL'): 11737,
}


def get_flight_distance(origin: str, dest: str) -> Tuple[float, bool]:
    """Returns (distance_km, is_estimated)."""
    key = (origin.upper(), dest.upper())
    if key in IATA_DISTANCES:
        return IATA_DISTANCES[key], False
    # Fallback: flag as estimated with 2000km default
    return 2000.0, True


def parse_date(val: str) -> date:
    """Try multiple date formats common in SAP and travel exports."""
    for fmt in ('%Y%m%d', '%d.%m.%Y', '%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y'):
        try:
            return datetime.strptime(val.strip(), fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Cannot parse date: {val!r}")


def normalise_unit(value: float, unit: str) -> Tuple[float, str]:
    """Convert fuel quantities to litres."""
    unit_upper = unit.upper().strip()
    factor = FUEL_UNIT_MAP.get(unit_upper, 1.0)
    return round(value * factor, 4), 'L'


# ---------------------------------------------------------------------------
# SAP Parser
# ---------------------------------------------------------------------------
def parse_sap(content: str) -> Tuple[List[Dict], List[Dict]]:
    """
    Parses a pipe-delimited SAP flat file.
    Expected columns (German headers as exported from SAP MM/FI):
      WERKS | BUKRS | LIFNR | MATNR | MENGE | MEINS | NETPR | WAERS | BEDAT | TXZ01 | FUEL_TYPE

    WERKS = Plant code
    BUKRS = Company code
    LIFNR = Vendor number
    MATNR = Material number
    MENGE = Quantity
    MEINS = Unit of measure
    NETPR = Net price
    WAERS = Currency
    BEDAT = Document date (YYYYMMDD)
    TXZ01 = Short text description
    FUEL_TYPE = diesel/petrol/natural_gas (we add this in our extract)
    """
    records, errors = [], []
    reader = csv.DictReader(io.StringIO(content), delimiter='|')

    PLANT_LOOKUP = {
        'IN01': 'Mumbai Plant', 'IN02': 'Delhi Plant',
        'IN03': 'Bangalore Plant', 'IN04': 'Hyderabad Plant',
    }

    for i, row in enumerate(reader, start=1):
        try:
            row = {k.strip(): v.strip() for k, v in row.items()}
            quantity = float(row['MENGE'].replace(',', '.'))
            unit = row['MEINS']
            qty_litres, norm_unit = normalise_unit(quantity, unit)

            doc_date = parse_date(row['BEDAT'])
            fuel_type = row.get('FUEL_TYPE', 'diesel').lower()

            ef_key = f"{fuel_type}_L"
            ef = EMISSION_FACTORS.get(ef_key, EMISSION_FACTORS['diesel_L'])
            co2e = round(qty_litres * ef, 4)

            plant_name = PLANT_LOOKUP.get(row['WERKS'], row['WERKS'])

            records.append({
                'row_number': i,
                'raw': dict(row),
                'scope': 1,
                'category': 'FUEL_STATIONARY',
                'description': row.get('TXZ01', ''),
                'activity_value': qty_litres,
                'activity_unit': norm_unit,
                'co2e_kg': co2e,
                'period_start': doc_date,
                'period_end': doc_date,
                'source_location': plant_name,
                'vendor_or_supplier': row.get('LIFNR', ''),
                'is_suspicious': qty_litres > 50000,
                'suspicious_reason': 'Quantity exceeds 50,000 L — verify with plant manager' if qty_litres > 50000 else '',
            })
        except Exception as e:
            errors.append({'row_number': i, 'error': str(e), 'raw': dict(row) if 'row' in dir() else {}})

    return records, errors


# ---------------------------------------------------------------------------
# Utility Parser
# ---------------------------------------------------------------------------
def parse_utility(content: str) -> Tuple[List[Dict], List[Dict]]:
    """
    Parses a utility portal CSV export (Green Button / common portal format).
    Expected columns:
      meter_id | billing_period_start | billing_period_end | consumption_kwh | demand_kw | tariff_code | supplier

    Notes:
    - billing periods don't align to calendar months (e.g., 18-day reads)
    - consumption_kwh may be in MWh on some portals — we detect and convert
    """
    records, errors = [], []
    reader = csv.DictReader(io.StringIO(content))

    for i, row in enumerate(reader, start=1):
        try:
            row = {k.strip(): v.strip() for k, v in row.items()}
            raw_value = float(row['consumption_kwh'].replace(',', ''))
            unit = row.get('unit', 'kWh').upper()

            # Convert MWh → kWh if portal exports in MWh
            if unit == 'MWH':
                kwh = raw_value * 1000
                original_unit = 'MWh'
            else:
                kwh = raw_value
                original_unit = 'kWh'

            period_start = parse_date(row['billing_period_start'])
            period_end = parse_date(row['billing_period_end'])

            co2e = round(kwh * EMISSION_FACTORS['electricity_kWh'], 4)

            # Flag: unusually high single-read consumption
            is_suspicious = kwh > 500000
            records.append({
                'row_number': i,
                'raw': dict(row),
                'scope': 2,
                'category': 'ELECTRICITY',
                'description': f"Meter {row['meter_id']} – {row.get('tariff_code','')}",
                'activity_value': kwh,
                'activity_unit': 'kWh',
                'normalized_value_kwh': kwh,
                'co2e_kg': co2e,
                'period_start': period_start,
                'period_end': period_end,
                'source_location': row['meter_id'],
                'vendor_or_supplier': row.get('supplier', ''),
                'is_suspicious': is_suspicious,
                'suspicious_reason': 'Consumption > 500,000 kWh — check for duplicate meter read' if is_suspicious else '',
            })
        except Exception as e:
            errors.append({'row_number': i, 'error': str(e), 'raw': dict(row) if row else {}})

    return records, errors


# ---------------------------------------------------------------------------
# Travel Parser
# ---------------------------------------------------------------------------
def parse_travel(content: str) -> Tuple[List[Dict], List[Dict]]:
    """
    Parses a Concur-style trip export CSV.
    Expected columns:
      trip_id | traveler_name | trip_date | transport_type | origin | destination |
      cabin_class | nights | amount_usd | currency | cost_center

    transport_type: FLIGHT | HOTEL | TAXI | TRAIN
    For FLIGHT: origin/destination are IATA codes
    For HOTEL: destination is city name, nights is required
    For TAXI/TRAIN: distance_km column (optional; estimated if missing)
    """
    records, errors = [], []
    reader = csv.DictReader(io.StringIO(content))

    for i, row in enumerate(reader, start=1):
        try:
            row = {k.strip(): v.strip() for k, v in row.items()}
            transport = row['transport_type'].upper()
            trip_date = parse_date(row['trip_date'])
            is_suspicious = False
            suspicious_reason = ''

            if transport == 'FLIGHT':
                origin = row['origin'].upper()
                dest = row['destination'].upper()
                dist_km, is_estimated = get_flight_distance(origin, dest)
                cabin = row.get('cabin_class', 'economy').lower()
                ef_key = 'flight_km_business' if cabin in ('business', 'first') else 'flight_km_economy'
                co2e = round(dist_km * EMISSION_FACTORS[ef_key], 4)
                if is_estimated:
                    is_suspicious = True
                    suspicious_reason = f'Route {origin}→{dest} not in distance table — used 2,000km estimate'
                records.append({
                    'row_number': i,
                    'raw': dict(row),
                    'scope': 3,
                    'category': 'TRAVEL_FLIGHT',
                    'description': f"{origin} → {dest} ({cabin})",
                    'activity_value': dist_km,
                    'activity_unit': 'km',
                    'co2e_kg': co2e,
                    'period_start': trip_date,
                    'period_end': trip_date,
                    'source_location': f"{origin}→{dest}",
                    'vendor_or_supplier': row.get('traveler_name', ''),
                    'is_suspicious': is_suspicious,
                    'suspicious_reason': suspicious_reason,
                })

            elif transport == 'HOTEL':
                nights = float(row.get('nights', 1))
                co2e = round(nights * EMISSION_FACTORS['hotel_night'], 4)
                records.append({
                    'row_number': i,
                    'raw': dict(row),
                    'scope': 3,
                    'category': 'TRAVEL_HOTEL',
                    'description': f"Hotel stay – {row.get('destination', '')}",
                    'activity_value': nights,
                    'activity_unit': 'nights',
                    'co2e_kg': co2e,
                    'period_start': trip_date,
                    'period_end': trip_date,
                    'source_location': row.get('destination', ''),
                    'vendor_or_supplier': row.get('traveler_name', ''),
                    'is_suspicious': False,
                    'suspicious_reason': '',
                })

            elif transport in ('TAXI', 'TRAIN'):
                dist_km = float(row.get('distance_km', 50))
                ef_key = 'taxi_km' if transport == 'TAXI' else 'train_km'
                co2e = round(dist_km * EMISSION_FACTORS[ef_key], 4)
                category = 'TRAVEL_GROUND'
                if not row.get('distance_km'):
                    is_suspicious = True
                    suspicious_reason = 'Distance not provided — used 50km default'
                records.append({
                    'row_number': i,
                    'raw': dict(row),
                    'scope': 3,
                    'category': category,
                    'description': f"{transport} – {row.get('origin','')} to {row.get('destination','')}",
                    'activity_value': dist_km,
                    'activity_unit': 'km',
                    'co2e_kg': co2e,
                    'period_start': trip_date,
                    'period_end': trip_date,
                    'source_location': row.get('origin', ''),
                    'vendor_or_supplier': row.get('traveler_name', ''),
                    'is_suspicious': is_suspicious,
                    'suspicious_reason': suspicious_reason,
                })
            else:
                errors.append({'row_number': i, 'error': f'Unknown transport_type: {transport}', 'raw': dict(row)})

        except Exception as e:
            errors.append({'row_number': i, 'error': str(e), 'raw': dict(row) if row else {}})

    return records, errors
