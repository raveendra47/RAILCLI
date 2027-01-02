"""Repair and enrich data/processed/stations_master.json using verified sources.

What this script does (fill-only on existing records, never overwrites non-empty
values):
  1. Normalizes literal sentinel values ("#N/A", "N/A", "NA") in `district` to "".
  2. Backfills missing `zone` and `state` from data/processed/stations_enriched.json
     (with *_source provenance set to "stations_enriched.json").
  3. Backfills missing `zone` / `division` on passenger & technical records from
     data/processed/station_data_master.csv (skipping placeholder values like "—").
  4. Adds missing route station codes found in data/Trains/*.json:
       - Verified renamed stations copied from legacy codes already in master
         (preserving the legacy codes untouched; preferring stations_enriched.json
         and data/reference/station_enrichment.json when present).
       - NPBR (Narayanpur Bazar), verified from eRail.
       - All other missing route codes present in stations_enriched.json and/or
         data/reference/station_enrichment.json (with coordinates).
  5. Re-sorts `all_stations_list` by `code`, rebuilds `code_lookup`, and updates
     `metadata.total_stations`, `metadata.station_types`, `metadata.enriched_sources`,
     and `metadata.enriched_at_fields`.

Dry-run is the default. Pass --apply to write data/processed/stations_master.json.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "data" / "processed" / "Stations" / "stations_master.json"
ENRICHED_ZONES = ROOT / "data" / "processed" / "Stations" / "stations_enriched.json"
ENRICHMENT_COORDS = ROOT / "data" / "reference" / "station_enrichment.json"
RAILGRID_GEO_COORDS = ROOT / "data" / "reference" / "railgrid_geo_coords.json"
MASTER_CSV = ROOT / "data" / "processed" / "station_data_master.csv"
TRAINS_DIR = ROOT / "data" / "processed" / "Routes"

SENTINELS = {"", "#n/a", "n/a", "na", "null", "none", "unknown", "-", "--", "—", "?"}

# Verified renamed Indian Railways stations: new_code -> (old_code, display_name, overrides)
VERIFIED_RENAMES: dict[str, tuple[str, str, dict[str, str]]] = {
    "VGLJ": ("JHS", "Veerangana Laxmibai Jhansi", {}),
    "RKMP": ("HBJ", "Rani Kamalapati", {"zone": "WCR", "division": "BHOPAL"}),
    "NDPM": ("HBD", "Narmadapuram", {}),
    "AYC": ("FD", "Ayodhya Cantt", {}),
    "BNRS": ("MUV", "Banaras", {}),
    "NITR": ("ITR", "NSC Bose Itwari", {}),
    "MBDP": ("PBH", "Ma Belhadevi Pratapgarh Jn", {}),
    "MCTM": ("UHP", "Mtyr C Tushar Mahajan Udhampur", {}),
    "CPSN": ("AWB", "Chhatrapati Sambhajinagar", {}),
    "TVCN": ("KCVL", "Thiruvananthapuram North", {}),
    "TVCS": ("NEM", "Thiruvananthapuram South", {"division": "TVC"}),
    "MSKT": ("KTHU", "MC Sunil Kathua", {"division": "JAMMU"}),
    "SMVJ": ("SMBJ", "Shri Mahaveerji", {}),
    # Section 1 web-verified renames & dual-code entries (legacy codes preserved)
    "MBLP": ("NHH", "Maharaja Bijli Pasi", {}),
    "MCDA": ("ANTU", "Maa Chandika Devi Dham Antu", {}),
    "SBTJ": ("BTJ", "Shanidev Dham Bishnathganj", {}),
    "GUGD": ("JAIS", "Guru Gorakhnath Dham", {}),
    "THWM": ("FTG", "Tapeshwarnath Dham", {}),
    "JAIC": ("KCJ", "Jais City", {}),
    "MABM": ("AKJ", "MAB Dham Akbarganj", {}),
    "ASBS": ("WGJ", "ASB Sultan Warisganj", {}),
    "MKDM": ("MFL", "Maa Kalikan Dham", {}),
    "DRSV": ("UMD", "Dharashiv", {}),
    "NKOT": ("DKNT", "New Kota", {}),
    "SJWB": ("JWB", "Sumerpur Jawai Bandh", {}),
    "NRLN": ("NRL", "Neral Jn", {}),
}

# Verified corrections to existing master records (explicit overwrite allowed).
VERIFIED_FIXES: dict[str, dict[str, str]] = {
    "BARA": {
        "zone": "NWR",
        "division": "JODHPUR",
        "source": "manual-verified (web: Bilara, Jodhpur)",
    },
}

# Cleanup overrides for newly added local-source stations with messy timetable labels
NEW_STATION_OVERRIDES: dict[str, dict[str, str]] = {
    "SMVB": {"name": "SMVT Bengaluru", "district": "Bengaluru Urban"},
}

# Verified stations missing from both legacy master and local enrichment files.
# Only confirmed fields are stored; unconfirmed district/division/zone/coords stay empty.
def _st(
    name: str,
    *,
    zone: str = "",
    division: str = "",
    state: str = "",
    district: str = "",
    station_type: str = "passenger",
    copy_coords_from: str = "",
    source: str = "manual-verified (Section 1 web review)",
) -> dict[str, str]:
    rec: dict[str, str] = {"name": name, "station_type": station_type, "source": source}
    if zone:
        rec["zone"] = zone
    if division:
        rec["division"] = division
    if state:
        rec["state"] = state
    if district:
        rec["district"] = district
    if copy_coords_from:
        rec["copy_coords_from"] = copy_coords_from
    return rec


VERIFIED_MANUAL_STATIONS: dict[str, dict[str, str]] = {
    "NPBR": _st("Narayanpur Bazar", zone="NCR", division="PRAYAGRAJ", state="Uttar Pradesh", district="Mirzapur", source="manual-verified (erail.in)"),
    # Batch 1-3 web-verified new passenger stations
    "BNJH": _st("Baranjh", zone="WCR", division="JABALPUR", state="Madhya Pradesh", district="Narsinghpur"),
    "RDBR": _st("Randia Baudpur", zone="ECOR", division="KHURDA ROAD", state="Odisha", district="Bhadrak"),
    "SIHT": _st("Sameli Halt", zone="ECR", division="SONPUR", state="Bihar", district="Katihar"),
    "TLKL": _st("Talakal", zone="SWR", division="HUBBALLI", state="Karnataka", district="Koppal"),
    "KDVI": _st("Kadavai", zone="KR", division="RN", state="Maharashtra", district="Ratnagiri"),
    "KLBN": _st("Kalambani Budruk", zone="KR", division="RN", state="Maharashtra", district="Ratnagiri"),
    "ACRN": _st("Achirne", zone="KR", division="RN", state="Maharashtra", district="Sindhudurg"),
    "KRPN": _st("Kharepatan Road", zone="KR", division="RN", state="Maharashtra", district="Sindhudurg"),
    "KULA": _st("Kulashekara", zone="SR", state="Karnataka", district="Mangaluru"),
    "PGRN": _st("New Piduguralla Jn", zone="SCR", division="GUNTUR", state="Andhra Pradesh"),
    "BPGJ": _st("Bharpura Pahleja Ghat Jn", zone="ECR", division="SONPUR", state="Bihar", district="Saran"),
    "LAKN": _st("Lakhan", zone="NR", division="MORADABAD", state="Uttar Pradesh", district="Hapur"),
    "AIAP": _st("Amari Adalpur", zone="ER", division="MALDA", state="Bihar"),
    "KTLO": _st("Kotlo", zone="SER", state="Jharkhand"),
    "RLPL": _st("Rama Lingaya Palle", zone="SCR", state="Andhra Pradesh"),
    "OHV": _st("Odhava", zone="NWR", division="JODHPUR", state="Gujarat", district="Banas Kantha"),
    "KHPR": _st("Khalipur", zone="WR", division="AHMEDABAD", state="Gujarat", district="Patan"),
    "MHNR": _st("Mahesh Nagar Halt", zone="NWR", division="JODHPUR", state="Rajasthan"),
    "BKTU": _st("Bari Khatu", zone="NWR", division="JODHPUR", state="Rajasthan"),
    "JRTB": _st("Jhartarbha", zone="ECOR", state="Odisha"),
    "NSGR": _st("Narasinghgarh", zone="ECOR", state="Odisha"),
    "SNPU": _st("Sonepur", zone="ECOR", state="Odisha"),
    "SGDN": _st("Sangaldan", zone="NR", division="JAMMU", state="Jammu And Kashmir", district="Ramban"),
    "KTHN": _st("Kathoun", zone="ER", state="Jharkhand"),
    # Odisha Khurda Road-Balangir (ECOR)
    "ATRI": _st("Atri PH", zone="ECOR", division="KHURDA ROAD", state="Odisha"),
    "DSPL": _st("Daspalla", zone="ECOR", division="KHURDA ROAD", state="Odisha"),
    "BOUH": _st("Boudh", zone="ECOR", state="Odisha"),
    "BRSR": _st("Biranarsinghpur", zone="ECOR", state="Odisha"),
    "PUKK": _st("Purunakatak", zone="ECOR", state="Odisha"),
    "JRMA": _st("Jharmunda", zone="ECOR", state="Odisha"),
    "PNPI": _st("Purunapani", zone="ECOR", state="Odisha"),
    "MKGD": _st("Manikagoda", zone="ECOR", state="Odisha"),
    "SAPD": _st("Sanapadar PH", zone="ECOR", state="Odisha"),
    "TRBI": _st("Taraboi PH", zone="ECOR", division="KHURDA ROAD", state="Odisha"),
    # Mizoram Bairabi-Sairang (NFR)
    "HRTK": _st("Hortoki", zone="NFR", state="Mizoram"),
    "KWNI": _st("Kawnpui", zone="NFR", state="Mizoram"),
    "MAKG": _st("Maulkhang", zone="NFR", state="Mizoram"),
    # Kashmir USBRL (NR)
    "SWKE": _st("Sawalkote", zone="NR", state="Jammu And Kashmir"),
    "DUGA": _st("Dugga", zone="NR", state="Jammu And Kashmir"),
    "RPAP": _st("Ratnipora Halt", zone="NR", state="Jammu And Kashmir", district="Pulwama"),
    # Haryana Rohtak-Hansi (NR)
    "GRHI": _st("Garhi", zone="NR", state="Haryana"),
    "MLKN": _st("Mundhal Kalan", zone="NR", state="Haryana"),
    "MAHM": _st("Meham", zone="NR", state="Haryana"),
    "BABH": _st("Behlba Halt", zone="NR", state="Haryana"),
    "KRKH": _st("Kharkara Halt", zone="NR", state="Haryana"),
    "MKMN": _st("Mokhra-Madina", zone="NR", state="Haryana"),
    "SRBH": _st("Shaheed Ramphal Balhara Halt", zone="NR", state="Haryana"),
    # Gujarat Vadodara-Ekta Nagar (WR)
    "GDWR": _st("Garudeshwar", zone="WR", state="Gujarat"),
    "MORY": _st("Moriya", zone="WR", state="Gujarat"),
    # Bihar Khagaria-Alauli / Hasanpur-Bithan (ECR)
    "ALUH": _st("Alauli", zone="ECR", state="Bihar"),
    "KMHN": _st("Kamathan", zone="ECR", state="Bihar"),
    "BSNP": _st("Bishunpur", zone="ECR", state="Bihar"),
    "BTHN": _st("Bithan", zone="ECR", state="Bihar"),
    "AMRA": _st("Amha Pipra", zone="ECR", state="Bihar"),
    "TMHA": _st("Thumha", zone="ECR", state="Bihar"),
    "BIGN": _st("Baigani", zone="ECR", state="Bihar", district="Darbhanga"),
    # Bihar Patna-Nawada (ECR / DANAPUR)
    "MACI": _st("Marachi Halt", zone="ECR", division="DANAPUR", state="Bihar"),
    "BUBA": _st("Bijubigha Halt", zone="ECR", division="DANAPUR", state="Bihar"),
    "FLCK": _st("Fazalchak", zone="ECR", division="DANAPUR", state="Bihar", district="Patna"),
    "GSPU": _st("Gauspur Halt", zone="ECR", division="DANAPUR", state="Bihar"),
    "TPSA": _st("Top Sarthua", zone="ECR", division="DANAPUR", state="Bihar"),
    "MLTI": _st("Malti", zone="ECR", division="DANAPUR", state="Bihar"),
    "MTKR": _st("Matokhar", zone="ECR", division="DANAPUR", state="Bihar"),
    # Bihar Araria-Galgalia (NFR / KATIHAR)
    "RHMP": _st("Rahamatpur", zone="NFR", division="KATIHAR", state="Bihar"),
    "BBRI": _st("Banshbari Halt", zone="NFR", division="KATIHAR", state="Bihar", district="Araria"),
    "KWPR": _st("Khawaspur Halt", zone="NFR", division="KATIHAR", state="Bihar"),
    "LXMP": _st("Lakxmipur", zone="NFR", division="KATIHAR", state="Bihar"),
    "BADA": _st("Bardha Halt", zone="NFR", division="KATIHAR", state="Bihar"),
    "KAGJ": _st("Kaliaganj", zone="NFR", division="KATIHAR", state="Bihar"),
    "TGCH": _st("Teragachh", zone="NFR", division="KATIHAR", state="Bihar"),
    "BIGJ": _st("Bibiganj", zone="NFR", division="KATIHAR", state="Bihar"),
    "TLSI": _st("Tulsia Halt", zone="NFR", division="KATIHAR", state="Bihar"),
    "PAKI": _st("Pawakhali", zone="NFR", division="KATIHAR", state="Bihar"),
    "KDGO": _st("Kadogaon Halt", zone="NFR", division="KATIHAR", state="Bihar"),
    "BDBR": _st("Bhogdbar Halt", zone="NFR", division="KATIHAR", state="Bihar"),
    # Bihar Deoria-Vaishali-Sonpur (ECR)
    "DEIA": _st("Deoria", zone="ECR", state="Bihar"),
    "PUKS": _st("Paru Khas", zone="ECR", state="Bihar"),
    "SARY": _st("Saraiya Halt", zone="ECR", state="Bihar"),
    # Maharashtra Wardha-Kalamb (CR / NAGPUR)
    "DELI": _st("Deoli", zone="CR", division="NAGPUR", state="Maharashtra", district="Wardha"),
    "BHID": _st("Bhidi", zone="CR", division="NAGPUR", state="Maharashtra"),
    "KALM": _st("Kalamb", zone="CR", division="NAGPUR", state="Maharashtra"),
    # Maharashtra Ahilyanagar-Beed (CR / PUNE)
    "RJIN": _st("Rajuri Navgan", zone="CR", division="PUNE", state="Maharashtra"),
    "RMOA": _st("Raimoha", zone="CR", division="PUNE", state="Maharashtra"),
    "VNWI": _st("Vighanwadi", zone="CR", division="PUNE", state="Maharashtra"),
    "JTNU": _st("Jatnandur", zone="CR", division="PUNE", state="Maharashtra"),
    "AMNE": _st("Amalner Bhandyache", zone="CR", division="PUNE", state="Maharashtra"),
    "HTLA": _st("Hatola", zone="CR", division="PUNE", state="Maharashtra"),
    "WTWI": _st("Wetalwadi", zone="CR", division="PUNE", state="Maharashtra"),
    "NAHT": _st("New Ashti", zone="CR", division="PUNE", state="Maharashtra", district="Beed"),
    # MP Devendra Nagar-Satna-Rewa-Churhat (WCR)
    "DVNR": _st("Devendra Nagar", zone="WCR", state="Madhya Pradesh"),
    "NAGD": _st("Nagod", zone="WCR", state="Madhya Pradesh"),
    "GGWT": _st("Govindgarh White Tiger", zone="WCR", state="Madhya Pradesh"),
    "BGWR": _st("Baghwar", zone="WCR", state="Madhya Pradesh"),
    "RPNN": _st("Rampur Naikin", zone="WCR", state="Madhya Pradesh"),
    "CHRT": _st("Churhat", zone="WCR", state="Madhya Pradesh"),
    "BETA": _st("Barethiya", zone="WCR", state="Madhya Pradesh"),
    "KRHI": _st("Karhi", zone="WCR", state="Madhya Pradesh"),
    "PHWI": _st("Phulwari", zone="WCR", state="Madhya Pradesh"),
    "SILP": _st("Silpara", zone="WCR", state="Madhya Pradesh"),
    # MP Pratapnagar-Dekakund (WR)
    "KADA": _st("Khandala MP", zone="WR", state="Madhya Pradesh"),
    "JOBT": _st("Jobat", zone="WR", state="Madhya Pradesh"),
    # Jharkhand Godda-Hansdiha-Jasidih-Dhanwar
    "KAKI": _st("Kakni", zone="ER", division="ASANSOL", state="Jharkhand"),
    "HRLT": _st("Harlatanr", zone="ER", division="ASANSOL", state="Jharkhand", district="Dumka"),
    "KHAA": _st("Kharaiadih", zone="ER", division="ASANSOL", state="Jharkhand"),
    "JKDK": _st("Jharkhand Dham Halt", zone="ECR", division="DHANBAD", state="Jharkhand", district="Giridih"),
    "CHPA": _st("Chhapar Halt", zone="ECR", division="DHANBAD", state="Jharkhand"),
    # Karnataka Hubballi-Kushtagi (SWR / HUBBALLI)
    "KHTI": _st("Kushtagi", zone="SWR", division="HUBBALLI", state="Karnataka"),
    "LNBI": _st("Linganabandi", zone="SWR", division="HUBBALLI", state="Karnataka"),
    "HAPR": _st("Hanamapur", zone="SWR", division="HUBBALLI", state="Karnataka"),
    "YLBA": _st("Yelburga", zone="SWR", division="HUBBALLI", state="Karnataka"),
    "SGNL": _st("Sanganal", zone="SWR", division="HUBBALLI", state="Karnataka"),
    "KANR": _st("Kukanur", zone="SWR", division="HUBBALLI", state="Karnataka"),
    "BBNH": _st("Bedra Bommanahalli", zone="SWR", division="MYSORE", state="Karnataka", district="Chitradurga"),
    "GEBL": _st("Gorebal", zone="SWR", state="Karnataka"),
    "DED": _st("Dandeli", zone="SWR", state="Karnataka"),
    # Puducherry Karaikal-Peralam (SR / TRICHY)
    "ABT": _st("Ambagarattur", zone="SR", division="TRICHY", state="Puduchery", district="Karaikal"),
    "TXR": _st("Thirunallaru", zone="SR", division="TRICHY", state="Puduchery", district="Karaikal"),
    "KVPT": _st("Karai-Kovilpathu", zone="SR", division="TRICHY", state="Puduchery", district="Karaikal"),
    # Rajasthan (WCR / KOTA & NWR / JODHPUR)
    "AKLA": _st("Aklera", zone="WCR", division="KOTA", state="Rajasthan"),
    "GATL": _st("Ghatoli", zone="WCR", division="KOTA", state="Rajasthan"),
    "BLRA": _st("Bilara", zone="NWR", division="JODHPUR", state="Rajasthan", district="Jodhpur", copy_coords_from="BARA"),
    # India-Nepal cross-border (foreign)
    "JKDN": _st("Janakpur Dham", state="Nepal", station_type="foreign", source="manual-verified (Section 1 web review: Nepal)"),
    # Batch 6a-6e remaining web-verified stations
    "KJRG": _st("Keshra-Katjuridanga", zone="SER", division="ADRA", state="West Bengal", district="Bankura"),
    "NLPI": _st("Nemalipuri", zone="SCR", division="GUNTUR", state="Andhra Pradesh"),
    "RPCA": _st("Rompicharla", zone="SCR", state="Andhra Pradesh"),
    "GYF": _st("Gooty Fort", zone="SCR", division="GUNTAKAL", state="Andhra Pradesh", district="Anantapur"),
    "APMR": _st("Appaipalli", zone="SCR", division="HYDERABAD", state="Telangana", district="Medak"),
    "LKDM": _st("Lakdaram", zone="SCR", division="HYDERABAD", state="Telangana"),
    "HRSG": _st("Harsingra Halt"),
    "KAC": _st("Kasap"),
    "CHAP": _st("Chhattarpur", state="Uttarakhand", district="Udham Singh Nagar"),
    "SVNI": _st("Sivni", zone="SECR", division="BILASPUR", state="Chhatisgarh"),
    "KRTP": _st("Kartoli Punjab", state="Punjab"),
    "NJAJ": _st("New Jhajha Jn"),
    "VNTD": _st("Vantada Halt"),
    "AGSN": _st("Agasan", zone="CR", division="MUMBAI", state="Maharashtra"),
    "KEU": _st("Kettur", state="Maharashtra"),
    "SSGM": _st("Sarsogram", zone="NCR", division="PRAYAGRAJ", state="Uttar Pradesh", district="Mirzapur"),
    "BCMR": _st("Bechimari", zone="NFR", state="Assam"),
    "CHAA": _st("Chapar", zone="NFR", state="Assam"),
    "HAY": _st("Hautley", zone="NFR", state="Assam"),
    "DSPR": _st("Dhansiripar", zone="NFR", division="LUMDING", state="Nagaland"),
    "DRDG": _st("Daridag", state="Jharkhand"),
    "HHAL": _st("Hehal", state="Jharkhand", district="Ramgarh"),
    "TDOK": _st("Taroki", zone="SECR", state="Chhatisgarh"),
    "URGR": _st("Udayagiri Ratnagiri Road", state="Odisha"),
    "RDHR": _st("Riddhapur", state="Maharashtra"),
    "NPKRP": _st("Nandanpur Kerarpara Halt", zone="NFR", division="KATIHAR", state="West Bengal"),
}

# 11 township/works/border halts matched by Section 2 name rules that may serve
# real ticketed passengers — kept as operational_category="passenger" pending review.
FLAGGED_PASSENGER_OVERRIDES: set[str] = {
    "BEY", "BHEL", "BKRO", "BPHB", "BRBH", "BTPH", "JUDW", "PCW", "PEW", "RCF", "RHE",
}

# 9 operational / non-passenger categories (391 Section 2 codes + JKDN Nepal).
# Does NOT alter existing station_type values; stored as operational_category.
OPERATIONAL_CATEGORIES: dict[str, list[str]] = {
    "loco_shed": ["AJLS", "AQ", "BDLS", "CLAS", "DLS-ERS", "DLWS", "DSRP", "ED-DLS", "PA-DLS", "RPM-ELS", "VCSV"],
    "yard_technical": [
        "AMIC", "AMLX", "ANKX", "AQX", "BAMY", "BDX", "BDYX", "BJUP", "BLYC", "BSBY", "BSLX", "BYP1",
        "BZAY", "CCRL", "DDCC", "DDYX", "DKJB", "ETYD", "HLIN", "IGPX", "ITMA", "JSRY", "KNWX", "KRCA",
        "KTTY", "LKOY", "LNLX", "MGMY", "NBQY", "NGNX", "NKG", "NKKH", "NPTY", "SGBB", "SMYD", "SNMY",
        "SYAE", "VY",
    ],
    "signaling": [
        "ACAB", "ADRE", "AJLE", "AKB", "AVBH", "BBBH", "BCCB", "BDA", "BDLC", "BDYD", "BEC", "BHAW",
        "BHBT", "BHBV", "BHCC", "BHCH", "BHHB", "BHOI", "BIEC", "BKAC", "BKCA", "BKLC", "BKSN", "BLCA",
        "BPHI", "BRGY", "BRGZ", "BSBN", "BSCN", "BTIA", "BTIB", "BTWN", "BTWR", "BVAC", "BVBC", "BWDA",
        "BWDB", "BYPW", "BYPY", "CABN", "CCAB", "CDO", "CNJO", "CORD", "CPNL", "CRAE", "DBLC", "DCAB",
        "DDAC", "DDBC", "DDCL", "DKJC", "DLCB", "DOKA", "DSAP", "DSBC", "DSBP", "DSNJ", "DTCC", "DVBH",
        "DWJN", "EOC", "ERSD", "ETB", "ETBC", "ETF", "FOCM", "FOCS", "GCAB", "GCCN", "GIMC", "GNCN",
        "GQLC", "GQLD", "GYJ", "HBQ", "HCAB", "HEOC", "HJN", "HNC", "IBH1", "IBH2", "IBH3", "IBH4",
        "IBH5", "IBH6", "IBHA", "IBHC", "IBHD", "IBHE", "IBHF", "IBHG", "IBHH", "INTY", "JBCN", "JCO",
        "JHSA", "JNCB", "JNCV", "JTJB", "K", "KANL", "KBS", "KCAB", "KGBC", "KIBH", "KIRO", "KIRW",
        "KLNJ", "KNCN", "KRMB", "KRPB", "KSCN", "KZJE", "KZJF", "LATI", "LBH", "LBZ", "LCAB", "LJKR",
        "LKCB", "LKJN", "LNKB", "LNKC", "LRJC", "LRNC", "MBCA", "MBCB", "MGSO", "MHSA", "MIX", "MMRB",
        "NEWC", "NFKA", "NFKB", "NFKN", "NFKS", "NGNC", "NGPD", "NNCN", "NWBV", "NWOC", "OBAC", "OHAN",
        "OKAC", "PFMA", "PFMB", "PKEO", "PYLA", "RGCR", "RLJC", "RPBC", "RTD", "RTMC", "RTME", "SBID",
        "SBTA", "SBTF", "SDBH", "SGAC", "SMDC", "SMPC", "SNEC", "SRRA", "SRRB", "STNC", "SUNW", "SZB",
        "TKDC", "TKEC", "TRNL", "UBCN", "UDLE", "UDLW", "UGNC", "UJNC", "UKEC", "UKWC", "ULTL", "URKC",
        "URKM", "VBC", "VGDC", "VHCH", "VKBH", "VMC", "VVBH", "WCB", "WDC", "WHPC", "X101", "X102",
        "X103", "XX-AMIB", "XX-AMIO", "XX-ANNB", "XX-ANNC", "XX-ASKC", "XX-AWRB", "XX-AWRC", "XX-AWRO",
        "XX-BAYL", "XX-BDBY", "XX-BDCB", "XX-BDCC", "XX-BDWO", "XX-BDXO", "XX-BECD", "XX-BECE", "XX-BGKB",
        "XX-BGKC", "XX-BGPB", "XX-BHBC", "XX-BHCC", "XX-BHRO", "XX-BKNC", "XX-BSBC", "XX-BTEC", "XX-BTEO",
        "XX-BTIC", "XX-BTICO", "XX-BTIO", "XX-CHRB", "XX-CHTB", "XX-CLDO", "XX-CNAO", "XX-CPHC", "XX-DDBC",
        "XX-DDCC", "XX-DKZO", "XX-DMGC", "XX-DSAO", "XX-ERNO", "XX-FBB", "XX-GIMB", "XX-GOCB", "XX-HGB",
        "XX-HGO", "XX-HPTB", "XX-HSRC", "XX-IAAO", "XX-JKEB", "XX-JMOA", "XX-JMOB", "XX-JNNB", "XX-JSGB",
        "XX-JSGO", "XX-JSPO", "YGM", "YLSC", "YPRA", "YYNGPI",
    ],
    "freight_terminal": [
        "ACDA", "BSGS", "CBKB", "CCTA", "COP", "DDJA", "ERG", "GHZ", "GMC", "HWHG", "KDAG", "KIG",
        "KLMG", "KONC", "KPGS", "SALK", "SGTY", "SHIG", "SZMG", "TSKG", "WDY",
    ],
    "industrial_siding": [
        "BHEG", "BSPC", "BTSS", "BVRB", "C", "CCSJ", "CLWS", "CSRR", "CSTN", "DCCS", "DCOP", "DEBS",
        "DFSD", "GDS", "GOEP", "HDCG", "IFCO", "IFFC", "IGCS", "KMPS", "KYNX", "MAW", "NEYT", "PCLS",
        "PLWS", "PNN", "RWH", "TDMS", "TGR1", "TGR2", "TGR3", "TLTM", "TTPT", "TWS", "VRLB", "XX-ICF",
    ],
    "border_interchange": ["DAKA", "DSN", "DSNB", "ISD", "JKDN", "JS", "KLNB"],
    "departmental_depot": [
        "BDRW", "BESY", "CQS", "ESDS", "JMSY", "JNQS", "KGPW", "KPAW", "LLHW", "PRLW", "PWO", "QRS", "WATW",
    ],
    "defense_railhead": ["NKMS", "PTMS"],
    "legacy_closed_gc": [
        "DE", "INDM", "ITRN", "JBPN", "JPF", "KSJF", "MYGL", "NABN", "PTKN", "RXUL", "SGUR", "VRLF",
    ],
}

OPERATIONAL_CATEGORY_BY_CODE: dict[str, str] = {
    code: cat for cat, codes in OPERATIONAL_CATEGORIES.items() for code in codes
}

TECH_NAME_RE = re.compile(
    r"\b("
    r"CABIN|YARD|SHED|DEPOT|BLOCK HUT|BLOCK|SIDING|BY\s*PASS|BYPASS|"
    r"EXCHANGE|EXCHNAGE|CHORD|LINK|GOODS|LOCO|COACHING|YD|"
    r"A CABIN|B CABIN|C CABIN|D CABIN|R\.?P\.?\s*CABIN"
    r")\b",
    re.IGNORECASE,
)

STATE_MAP = {
    "JAMMU & KASHMIR": "Jammu And Kashmir",
    "JAMMU AND KASHMIR": "Jammu And Kashmir",
    "CHHATTISGARH": "Chhatisgarh",
    "CHHATISGARH": "Chhatisgarh",
    "PUDUCHERRY": "Puduchery",
    "PUDUCHERY": "Puduchery",
    "UTTARANCHAL": "Uttarakhand",
    "ORISSA": "Odisha",
    "DELHI (NCT)": "Delhi",
    "NCT OF DELHI": "Delhi",
}

TOKEN_UPPER = {"JN", "NSC", "MC", "SMVT", "RRTS", "BG", "MG", "NG", "PH", "BHEL", "NIT", "IIT", "IIM", "HSL", "DFC"}


def is_missing(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in SENTINELS
    if isinstance(value, dict):
        return not value or is_missing(value.get("lat")) or is_missing(value.get("lon"))
    return False


def valid_india_coords(lat: object, lon: object) -> dict[str, float] | None:
    try:
        fla, flo = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if 5.0 <= fla <= 38.5 and 67.0 <= flo <= 98.5:
        return {"lat": fla, "lon": flo}
    return None


def norm_state(raw: str | None) -> str:
    if is_missing(raw):
        return ""
    text = re.sub(r"\s+", " ", str(raw).strip())
    upper = text.upper()
    if upper in STATE_MAP:
        return STATE_MAP[upper]
    return text.title()


def format_station_name(raw: str, code: str) -> str:
    text = re.sub(r"\s+", " ", str(raw or "").strip())
    if not text:
        return code
    # Preserve mixed-case names as-is; clean up ALL-CAPS names from timetables.
    if text != text.upper():
        return text
    parts = text.title().split(" ")
    cleaned = []
    for p in parts:
        up = p.strip("()").upper()
        if up in TOKEN_UPPER:
            cleaned.append(p.upper())
        else:
            cleaned.append(p)
    return " ".join(cleaned)


def infer_station_type(name: str, code: str) -> str:
    if TECH_NAME_RE.search(name or ""):
        return "technical"
    return "passenger"


def load_route_stats() -> tuple[Counter[str], dict[str, str]]:
    counts: Counter[str] = Counter()
    names: dict[str, str] = {}
    for path in sorted(glob.glob(str(TRAINS_DIR / "*.json"))):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for train in data.values():
            seen_in_train: set[str] = set()
            for stop in train.get("route") or []:
                code = str(stop.get("station_code") or "").strip().upper()
                if not code:
                    continue
                if code not in seen_in_train:
                    counts[code] += 1
                    seen_in_train.add(code)
                nm = str(stop.get("station_name") or "").strip()
                if nm and code not in names:
                    names[code] = nm
    return counts, names


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="Write changes to stations_master.json")
    args = ap.parse_args()

    master = json.loads(MASTER.read_text(encoding="utf-8"))
    stations: list[dict] = master["all_stations_list"]
    by_code: dict[str, dict] = {str(r.get("code") or "").strip().upper(): r for r in stations if r.get("code")}

    enriched_raw = json.loads(ENRICHED_ZONES.read_text(encoding="utf-8"))
    sp_flat: dict[str, tuple[str, dict]] = {}
    for zone, items in enriched_raw.items():
        if is_missing(zone):
            continue
        for item in items:
            code = str(item.get("StationCode") or "").strip().upper()
            if code:
                sp_flat[code] = (str(zone).strip(), item)

    coords_ref: dict[str, dict] = json.loads(ENRICHMENT_COORDS.read_text(encoding="utf-8"))

    csv_by_code: dict[str, dict] = {}
    with MASTER_CSV.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            code = str(row.get("code") or "").strip().upper()
            if code:
                csv_by_code[code] = row

    route_counts, route_names = load_route_stats()
    stats: Counter[str] = Counter()

    # 1. Normalize sentinel values in district (e.g. "#N/A" -> "")
    for rec in stations:
        dist = rec.get("district")
        if isinstance(dist, str) and dist.strip().lower() in SENTINELS and dist != "":
            rec["district"] = ""
            stats["district_sentinel_cleared"] += 1

    # 2. Backfill existing missing zone & state from stations_enriched.json
    for code, rec in by_code.items():
        sp_entry = sp_flat.get(code)
        if not sp_entry:
            continue
        sp_zone, sp_item = sp_entry
        if is_missing(rec.get("zone")) and not is_missing(sp_zone):
            rec["zone"] = sp_zone
            rec["zone_source"] = "stations_enriched.json"
            stats["zone_filled_enriched"] += 1
        if is_missing(rec.get("division")) and not is_missing(sp_item.get("Division")):
            rec["division"] = str(sp_item["Division"]).strip().upper()
            rec["division_source"] = "stations_enriched.json"
            stats["division_filled_enriched"] += 1
        if is_missing(rec.get("state")) and not is_missing(sp_item.get("State")):
            rec["state"] = norm_state(sp_item["State"])
            rec["state_source"] = "stations_enriched.json"
            stats["state_filled_enriched"] += 1

    # 3. Backfill missing zone/division on passenger & technical records from station_data_master.csv
    for code, rec in by_code.items():
        if rec.get("station_type") not in ("passenger", "technical"):
            continue
        crow = csv_by_code.get(code)
        if not crow:
            continue
        if is_missing(rec.get("zone")) and not is_missing(crow.get("zone")):
            rec["zone"] = str(crow["zone"]).strip().upper()
            rec["zone_source"] = "station_data_master.csv"
            stats["zone_filled_csv"] += 1
        if is_missing(rec.get("division")) and not is_missing(crow.get("division")):
            rec["division"] = str(crow["division"]).strip().upper()
            rec["division_source"] = "station_data_master.csv"
            stats["division_filled_csv"] += 1

    # 3b. Apply explicit verified corrections to existing records
    for code, fix in VERIFIED_FIXES.items():
        rec = by_code.get(code)
        if not rec:
            continue
        changed = False
        for field in ("zone", "division", "state", "district"):
            if field in fix and rec.get(field) != fix[field]:
                rec[field] = fix[field]
                rec[f"{field}_source"] = fix["source"]
                changed = True
        if changed:
            stats["verified_fixes_applied"] += 1

    # 3c. Backfill missing coordinates (fill-only, India bounds) from railgrid_geo_coords.json
    if RAILGRID_GEO_COORDS.exists():
        rg_coords: dict[str, dict] = json.loads(RAILGRID_GEO_COORDS.read_text(encoding="utf-8"))
        for code, info in rg_coords.items():
            rec = by_code.get(code.upper())
            if not rec or not is_missing(rec.get("coordinates")):
                continue
            coords = valid_india_coords(info.get("lat"), info.get("lng"))
            if coords:
                rec["coordinates"] = coords
                rec["coordinates_source"] = "railgrid_geo.json"
                stats["coords_filled_railgrid_geo"] += 1

    def add_record(code: str, rec: dict) -> None:
        stations.append(rec)
        by_code[code] = rec
        stats["stations_added"] += 1

    # 4a. Add verified renamed stations
    for new_code, (old_code, display_name, overrides) in VERIFIED_RENAMES.items():
        if new_code in by_code:
            continue
        old_rec = by_code.get(old_code)
        if not old_rec:
            continue
        sp_entry = sp_flat.get(new_code)
        sr_entry = coords_ref.get(new_code) or {}

        zone = overrides.get("zone") or (sp_entry[0] if sp_entry else "") or old_rec.get("zone") or ""
        zone_src = (
            "manual-verified (rename)" if "zone" in overrides
            else "stations_enriched.json" if sp_entry
            else f"renamed_from:{old_code}"
        )
        division = (
            overrides.get("division")
            or (str(sp_entry[1].get("Division") or "").strip().upper() if sp_entry else "")
            or old_rec.get("division")
            or ""
        )
        div_src = (
            "manual-verified (rename)" if "division" in overrides
            else "stations_enriched.json" if (sp_entry and not is_missing(sp_entry[1].get("Division")))
            else f"renamed_from:{old_code}"
        )
        state = (
            norm_state(sp_entry[1].get("State")) if (sp_entry and not is_missing(sp_entry[1].get("State")))
            else old_rec.get("state") or ""
        )
        district = old_rec.get("district") or ""

        coords = valid_india_coords(sr_entry.get("lat"), sr_entry.get("lng"))
        coords_src = "station_enrichment.json"
        if not coords:
            old_coords = old_rec.get("coordinates") or {}
            coords = valid_india_coords(old_coords.get("lat"), old_coords.get("lon"))
            coords_src = f"renamed_from:{old_code}"

        new_rec: dict = {
            "code": new_code,
            "name": display_name,
            "district": district,
            "state": state,
            "trains_passing": int(route_counts.get(new_code, 0)),
            "zone": zone,
            "zone_source": zone_src,
            "division": division,
            "division_source": div_src,
            "state_source": "stations_enriched.json" if (sp_entry and not is_missing(sp_entry[1].get("State"))) else f"renamed_from:{old_code}",
            "station_type": "passenger",
        }
        if coords:
            new_rec["coordinates"] = coords
            new_rec["coordinates_source"] = coords_src
        add_record(new_code, new_rec)
        stats["renamed_stations_added"] += 1

    # 4b. Add verified manual stations (only confirmed fields stored)
    for code, info in VERIFIED_MANUAL_STATIONS.items():
        if code in by_code:
            continue
        src = info["source"]
        rec: dict = {
            "code": code,
            "name": info["name"],
            "district": info.get("district", ""),
            "state": info.get("state", ""),
            "trains_passing": int(route_counts.get(code, 0)),
            "station_type": info.get("station_type", "passenger"),
        }
        if rec["state"]:
            rec["state_source"] = src
        if info.get("zone"):
            rec["zone"] = info["zone"]
            rec["zone_source"] = src
        if info.get("division"):
            rec["division"] = info["division"]
            rec["division_source"] = src
        copy_src_code = info.get("copy_coords_from")
        if copy_src_code and copy_src_code in by_code:
            old_coords = by_code[copy_src_code].get("coordinates") or {}
            coords = valid_india_coords(old_coords.get("lat"), old_coords.get("lon"))
            if coords:
                rec["coordinates"] = coords
                rec["coordinates_source"] = f"copied_from:{copy_src_code}"
        add_record(code, rec)
        stats["manual_stations_added"] += 1

    # 4c. Add remaining missing route station codes available in local enrichment files
    missing_route_codes = sorted(set(route_counts) - set(by_code))
    for code in missing_route_codes:
        sp_entry = sp_flat.get(code)
        sr_entry = coords_ref.get(code) or {}
        coords = valid_india_coords(sr_entry.get("lat"), sr_entry.get("lng"))
        if not sp_entry and not coords:
            continue

        raw_name = (
            route_names.get(code)
            or (sp_entry[1].get("StationName") if sp_entry else "")
            or code
        )
        ovr = NEW_STATION_OVERRIDES.get(code) or {}
        name = ovr.get("name") or format_station_name(raw_name, code)
        rec = {
            "code": code,
            "name": name,
            "district": ovr.get("district", ""),
            "state": norm_state(sp_entry[1].get("State")) if (sp_entry and not is_missing(sp_entry[1].get("State"))) else "",
            "trains_passing": int(route_counts.get(code, 0)),
            "station_type": infer_station_type(name, code),
        }
        if rec["state"]:
            rec["state_source"] = "stations_enriched.json"
        if sp_entry:
            rec["zone"] = sp_entry[0]
            rec["zone_source"] = "stations_enriched.json"
            div = sp_entry[1].get("Division")
            if not is_missing(div):
                rec["division"] = str(div).strip().upper()
                rec["division_source"] = "stations_enriched.json"
        if coords:
            rec["coordinates"] = coords
            rec["coordinates_source"] = "station_enrichment.json"
        add_record(code, rec)
        stats["local_route_stations_added"] += 1

    # 5a. Assign operational_category (Categories 1-9 vs passenger/invalid/technical)
    # Does NOT overwrite station_type; FLAGGED_PASSENGER_OVERRIDES stay "passenger".
    for rec in stations:
        code = str(rec.get("code") or "").strip().upper()
        if code in FLAGGED_PASSENGER_OVERRIDES:
            cat = "passenger"
        elif code in OPERATIONAL_CATEGORY_BY_CODE:
            cat = OPERATIONAL_CATEGORY_BY_CODE[code]
        elif rec.get("station_type") == "invalid":
            cat = "invalid_unmatched"
        elif rec.get("station_type") == "technical":
            cat = "technical_unmatched"
        elif rec.get("station_type") == "foreign":
            cat = "foreign"
        else:
            cat = "passenger"
        if rec.get("operational_category") != cat:
            rec["operational_category"] = cat
            stats["operational_category_set"] += 1

    # 5b. Re-sort, rebuild code_lookup, and update metadata
    stations.sort(key=lambda r: str(r.get("code") or ""))
    master["code_lookup"] = {r["code"]: r for r in stations if r.get("code")}

    meta = master.setdefault("metadata", {})
    meta["total_stations"] = len(stations)
    meta["station_types"] = dict(sorted(Counter(r.get("station_type", "passenger") for r in stations).items()))
    meta["operational_categories"] = dict(sorted(Counter(r.get("operational_category", "passenger") for r in stations).items()))
    meta["operational_category_note"] = (
        "Fine-grained operational classification layered alongside station_type: "
        "passenger | loco_shed | yard_technical | signaling | freight_terminal | "
        "industrial_siding | border_interchange | departmental_depot | defense_railhead | "
        "legacy_closed_gc | invalid_unmatched | technical_unmatched | foreign. "
        "11 flagged township/works/border halts (BEY, BHEL, BKRO, BPHB, BRBH, BTPH, JUDW, PCW, PEW, RCF, RHE) "
        "remain 'passenger' pending individual review."
    )
    sources = meta.setdefault("enriched_sources", [])
    for src in (
        "data/processed/stations_enriched.json",
        "data/processed/station_data_master.csv",
        "verified_renames (renamed IR stations)",
        "verified_section1 (web-verified route stations)",
        "operational_categories_v1 (9-category filter)",
    ):
        if src not in sources:
            sources.append(src)
    meta["enriched_at_fields"] = sorted(
        set(meta.get("enriched_at_fields", [])) | {"coordinates", "division", "operational_category", "state", "zone"}
    )

    # 6. Prepare station_data_master.csv sync (preserve existing enrichment columns;
    #    fill-only on blank/sentinel cells, apply VERIFIED_FIXES, append missing codes,
    #    add trailing operational_category column).
    with MASTER_CSV.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        csv_fields = list(reader.fieldnames or [])
        csv_rows = list(reader)

    csv_had_op_col = "operational_category" in csv_fields
    if not csv_had_op_col:
        csv_fields.append("operational_category")
        stats["csv_operational_category_col_added"] += 1

    csv_map: dict[str, dict] = {}
    for row in csv_rows:
        code = str(row.get("code") or "").strip().upper()
        if not code:
            continue
        csv_map[code] = row
        mrec = master["code_lookup"].get(code)
        if not mrec:
            continue

        # Clear literal sentinels on synced text columns
        for col in ("district", "state", "zone", "division"):
            val = row.get(col)
            if isinstance(val, str) and val.strip().lower() in SENTINELS and val != "":
                row[col] = ""
                stats["csv_sentinel_cleared"] += 1

        # Explicit verified fixes (e.g. BARA)
        if code in VERIFIED_FIXES:
            fix = VERIFIED_FIXES[code]
            for col in ("zone", "division", "state", "district"):
                if col in fix and row.get(col) != fix[col]:
                    row[col] = fix[col]
                    stats["csv_verified_fixes_applied"] += 1

        # Fill-only from stations_master.json
        coords = mrec.get("coordinates") or {}
        fill_pairs = (
            ("district", mrec.get("district") or ""),
            ("state", mrec.get("state") or ""),
            ("zone", mrec.get("zone") or ""),
            ("division", mrec.get("division") or ""),
            ("latitude", str(coords["lat"]) if valid_india_coords(coords.get("lat"), coords.get("lon")) else ""),
            ("longitude", str(coords["lon"]) if valid_india_coords(coords.get("lat"), coords.get("lon")) else ""),
        )
        for col, mval in fill_pairs:
            if col in csv_fields and is_missing(row.get(col)) and not is_missing(mval):
                row[col] = mval
                stats["csv_fields_backfilled"] += 1

        op_cat = mrec.get("operational_category", "passenger")
        if row.get("operational_category") != op_cat:
            row["operational_category"] = op_cat
            stats["csv_operational_category_set"] += 1

    # Append master codes missing from CSV
    for code, mrec in master["code_lookup"].items():
        if code in csv_map:
            continue
        coords = mrec.get("coordinates") or {}
        valid_c = valid_india_coords(coords.get("lat"), coords.get("lon"))
        new_row = {col: "" for col in csv_fields}
        new_row.update({
            "code": code,
            "station_name": mrec.get("name") or code,
            "district": mrec.get("district") or "",
            "state": mrec.get("state") or "",
            "latitude": str(valid_c["lat"]) if valid_c else "",
            "longitude": str(valid_c["lon"]) if valid_c else "",
            "zone": mrec.get("zone") or "",
            "division": mrec.get("division") or "",
            "operational_category": mrec.get("operational_category", "passenger"),
            "notes": mrec.get("zone_source") or mrec.get("state_source") or "",
        })
        missing_cols = [c for c in ("district", "state", "latitude", "longitude", "zone", "division") if not new_row.get(c)]
        new_row["missing_fields"] = ", ".join(missing_cols)
        csv_rows.append(new_row)
        csv_map[code] = new_row
        stats["csv_rows_added"] += 1

    csv_rows.sort(key=lambda r: str(r.get("code") or "").strip().upper())

    # Summary stats
    print("Stats:", json.dumps(dict(stats), indent=2, sort_keys=True))
    print("Total stations (JSON):", len(stations))
    print("Total stations (CSV):", len(csv_rows))
    print("Station types:", meta["station_types"])
    print("Operational categories:", json.dumps(meta["operational_categories"], indent=2, sort_keys=True))
    remaining_route_missing = sorted(set(route_counts) - set(master["code_lookup"]))
    print(f"Remaining route codes missing from master: {len(remaining_route_missing)}")

    # Field completeness for passenger stations
    pax = [r for r in stations if r.get("station_type") == "passenger"]
    print(f"\nPassenger station missing counts (total={len(pax)}):")
    for field in ("district", "state", "zone", "division", "coordinates"):
        m = sum(1 for r in pax if is_missing(r.get(field)))
        print(f"  {field:12s}: {m:5d} ({100 * m / len(pax):.2f}%)")

    # Sentinel check
    leftover_hash_na = sum(1 for r in stations if isinstance(r.get("district"), str) and r["district"].strip().lower() == "#n/a")
    print(f"Leftover '#N/A' districts: {leftover_hash_na}")

    if not args.apply:
        print("\nDry-run: no files written (pass --apply to write stations_master.json and station_data_master.csv)")
        return

    MASTER.write_text(json.dumps(master, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nWrote {MASTER}")

    with MASTER_CSV.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=csv_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(csv_rows)
    print(f"Wrote {MASTER_CSV}")


if __name__ == "__main__":
    main()
