import math
from src.paths import PROJECT_ROOT
from src.utils import load_json
from src.constants import AC_CLASSES


class CancellationCalculator:
    def __init__(self, scrape_dir: str | None = None) -> None:
        self.scrape_dir = scrape_dir or PROJECT_ROOT
        self._surcharges = None

    @property
    def surcharges(self) -> dict:
        if self._surcharges is None:
            self._surcharges = load_json(
                self.scrape_dir + "/data/reference/surcharges.json"
            )
        return self._surcharges

    @property
    def rules(self) -> dict:
        return self.surcharges.get("cancellation", {})

    @property
    def flat_charges(self) -> dict:
        return self.rules.get("confirmed_ticket", {}).get("flat_charge", {})

    @staticmethod
    def is_strict_cancellation_train(train_category: str = "", train_name: str = "", class_code: str = "", service_profile: str = "") -> bool:
        if str(service_profile or "").strip().lower() in ("vande_bharat_sleeper", "amrit_bharat_2"):
            return True
        cat = str(train_category or "").strip().lower()
        name = str(train_name or "").strip().lower()
        cls = str(class_code or "").strip().upper()
        if cat in ("amrit bharat", "amrit bharat ii") or "amrit bharat" in name or "amritbharat" in name:
            return True
        if cat == "vande bharat sleeper":
            return True
        if ("vande bharat" in name or "vandebharat" in name or "vb sleeper" in name) and "sleeper" in name:
            return True
        if cat == "vande bharat" and (cls in ("SL", "3A", "3E", "2A", "1A") or "sleeper" in name):
            return True
        return False

    def calc_cancellation(
        self,
        base_fare: int | float,
        class_code: str,
        hours_before: float | None,
        quota: str = "GN",
        status: str = "confirmed",
        train_category: str = "",
        train_name: str = "",
        service_profile: str = "",
    ) -> dict:
        base_fare = max(0, int(base_fare))
        cls = class_code.upper()
        status = status.lower().strip()
        quota = quota.upper().strip()

        if quota in ("PREMIUM_TATKAL", "PT"):
            return {
                "charge": base_fare,
                "gst": 0,
                "no_refund": True,
                "note": "Premium Tatkal - no refund on any cancellation",
            }

        if quota == "TATKAL" and status == "confirmed":
            return {
                "charge": base_fare,
                "gst": 0,
                "no_refund": True,
                "note": "Confirmed Tatkal - no refund",
            }

        if status in ("rac", "waitlisted"):
            clerkage = 60
            charge = min(clerkage, base_fare)
            gst = self._calc_gst(charge, cls)
            return {
                "charge": charge,
                "gst": gst,
                "no_refund": False,
                "note": "{} ticket - Rs.{} clerkage per passenger".format(
                    "RAC" if status == "rac" else "Waitlisted", clerkage
                ),
            }

        if status == "confirmed":
            if self.is_strict_cancellation_train(train_category, train_name, cls, service_profile=service_profile):
                if hours_before is None or hours_before >= 72:
                    charge = min(int(math.ceil(0.25 * base_fare)), base_fare)
                    gst = self._calc_gst(charge, cls)
                    return {
                        "charge": charge,
                        "gst": gst,
                        "no_refund": False,
                        "note": "Vande Bharat Sleeper / Amrit Bharat II (G.S.R. 41(E)) - 25% cancellation charge (>72h, no flat fee)",
                    }
                if hours_before >= 8:
                    charge = min(int(math.ceil(0.50 * base_fare)), base_fare)
                    gst = self._calc_gst(charge, cls)
                    return {
                        "charge": charge,
                        "gst": gst,
                        "no_refund": False,
                        "note": "Vande Bharat Sleeper / Amrit Bharat II (G.S.R. 41(E)) - 50% cancellation charge (72h to 8h)",
                    }
                return {
                    "charge": base_fare,
                    "gst": 0,
                    "no_refund": True,
                    "note": "Vande Bharat Sleeper / Amrit Bharat II (G.S.R. 41(E)) - no refund under 8 hours",
                }

            flat = self.flat_charges.get(cls, 60)

            if hours_before is None or hours_before >= 72:
                charge = flat
            elif hours_before >= 24:
                charge = max(flat, int(math.ceil(0.25 * base_fare)))
            elif hours_before >= 8:
                charge = max(flat, int(math.ceil(0.50 * base_fare)))
            else:
                return {
                    "charge": base_fare,
                    "gst": 0,
                    "no_refund": True,
                    "note": "No refund - less than 8 hours before departure",
                }

            charge = min(charge, base_fare)
            gst = self._calc_gst(charge, cls)
            return {"charge": charge, "gst": gst, "no_refund": False, "note": "Confirmed ticket - cancellation charge applied"}

        return {"charge": base_fare, "gst": 0, "no_refund": True, "note": "Unknown status/quota combination - full deduction"}

    def _calc_gst(self, charge, cls):
        if cls in AC_CLASSES and charge > 0:
            return math.ceil(charge * 0.05)
        return 0
