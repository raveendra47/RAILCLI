CLS_ATTR = ["1A", "2A", "3A", "3E", "SL", "CC", "EC", "EA", "EV", "2S", "UG", "GS", "FC", "VS"]
AC_CLASSES = {"1A", "2A", "3A", "3E", "CC", "EC", "EA", "EV"}
NON_AC_CLASSES = {"SL", "2S", "GS", "UG", "VS", "FC"}
CLASS_ALIASES = {"UG": "GS", "CC2": "CC", "CC3": "CC", "CC4": "CC", "EC2": "EC", "EC3": "EC", "EC4": "EC"}

CATEGORY_TO_FILE = {
    "Vande Bharat": "Vande_Bharat.json",
    "Amrit Bharat": "Amrit_Bharat.json",
    "Namo Bharat RRTS": "Namo_Bharat.json",
    "Rajdhani": "Rajdhani.json",
    "Duronto": "Duronto.json",
    "Shatabdi": "Shatabdi.json",
    "Jan Shatabdi": "Jan_Shatabdi.json",
    "Humsafar": "Humsafar.json",
    "Garib Rath": "Garib_Rath.json",
    "Suvidha": "Suvidha.json",
    "Superfast": "Superfast.json",
    "Express/Mail": "Express_Mail.json",
    "Passenger/Local": "Passenger_Local.json",
    "Others/Special": "Express_Mail.json",
}

CLASS_LABELS = {
    "1A": "AC First Class", "2A": "AC 2-Tier", "3A": "AC 3-Tier",
    "3E": "AC 3 Economy", "CC": "Chair Car", "EC": "Executive",
    "EV": "AC Vistadome", "EA": "Executive Anubhuti",
    "SL": "Sleeper", "2S": "Second Sitting", "FC": "First Class",
    "GS": "General", "VS": "Vistadome",
}

QUOTA_OPTIONS = [("GN", "General"), ("TATKAL", "Tatkal"), ("PREMIUM_TATKAL", "Premium Tatkal")]

BERTH_LABELS = {
    "LB": "Lower Berth", "MB": "Middle Berth", "UB": "Upper Berth",
    "SL": "Side Lower", "SU": "Side Upper", "WS": "Window Seat",
}
