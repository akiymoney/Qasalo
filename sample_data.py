# QASALO fictional sample records. NOT real data.

_KEYS = ("id", "apn", "county", "state", "acres", "status", "owner", "asking", "updated")
_P = [
    ("P001", "101-22-004", "Pinal", "AZ", 2.5, "Researched", "S01", 8500, "2026-11-03"),
    ("P002", "101-22-011", "Pinal", "AZ", 5.0, "Researched", "S02", 12000, "2026-11-05"),
    ("P003", "102-40-217", "Pinal", "AZ", 1.25, "Contacted", "S03", 6500, "2026-11-09"),
    ("P004", "103-18-090", "Mohave", "AZ", 10.0, "Researched", "S04", 15000, "2026-11-02"),
    ("P005", "103-18-102", "Mohave", "AZ", 2.0, "Contacted", "S05", 7000, "2026-11-10"),
    ("P006", "104-77-310", "Mohave", "AZ", 20.0, "Negotiating", "S06", 24000, "2026-11-17"),
    ("P007", "TAO-0451", "Taos", "NM", 5.0, "Researched", "S07", 9000, "2026-11-06"),
    ("P008", "TAO-0467", "Taos", "NM", 3.0, "Contacted", "S08", 6000, "2026-11-12"),
    ("P009", "TAO-0502", "Taos", "NM", 40.0, "Negotiating", "S09", 38000, "2026-11-18"),
    ("P010", "OTR-1180", "Otero", "NM", 1.0, "Researched", "S10", 3500, "2026-11-01"),
    ("P011", "OTR-1195", "Otero", "NM", 2.5, "Contacted", "S01", 5200, "2026-11-13"),
    ("P012", "OTR-1203", "Otero", "NM", 10.0, "Under Contract", "S02", 11000, "2026-11-19"),
    ("P013", "HRN-3302", "Hernando", "FL", 0.5, "Researched", "S03", 14000, "2026-11-04"),
    ("P014", "HRN-3317", "Hernando", "FL", 1.0, "Contacted", "S04", 18000, "2026-11-14"),
    ("P015", "HRN-3340", "Hernando", "FL", 0.75, "Negotiating", "S05", 16500, "2026-11-20"),
    ("P016", "HRN-3358", "Hernando", "FL", 1.5, "Listed", "S06", 27000, "2026-11-08"),
    ("P017", "BAS-7001", "Bastrop", "TX", 5.0, "Under Contract", "S07", 42000, "2026-11-21"),
    ("P018", "BAS-7014", "Bastrop", "TX", 8.0, "Listed", "S08", 55000, "2026-11-11"),
    ("P019", "BAS-7022", "Bastrop", "TX", 2.0, "Sold", "S09", 21000, "2026-10-28"),
    ("P020", "BAS-7035", "Bastrop", "TX", 3.5, "Sold", "S10", 30000, "2026-10-15"),
]
PROPERTIES = [dict(zip(_KEYS, row)) for row in _P]

_SKEYS = ("id", "name", "responded", "last_response", "note")
_S = [
    ("S01", "Alder Ridge Holdings", True, "2026-11-18", "Interested, wants a call"),
    ("S02", "Dana Whitfield", True, "2026-11-20", "Asked for a written offer"),
    ("S03", "Marcus Oyelaran", False, None, "No response yet"),
    ("S04", "Lena Castellano", False, None, "No response yet"),
    ("S05", "Tom Brightwater", True, "2026-11-16", "Countered higher"),
    ("S06", "Priya Nandakumar", True, "2026-11-21", "Ready to negotiate"),
    ("S07", "Eli Hartmann", False, None, "No response yet"),
    ("S08", "Rosa Delgado-Park", True, "2026-11-11", "Declined for now"),
    ("S09", "Gus Lindqvist", True, "2026-11-19", "Negotiating price"),
    ("S10", "Mei-Ling Okafor", False, None, "No response yet"),
]
SELLERS = [dict(zip(_SKEYS, row)) for row in _S]
