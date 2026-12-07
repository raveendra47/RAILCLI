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

    def calc_cancellation(self, base_fare: int | float, class_code: str, hours_before: float | None, quota: str = "GN", status: str = "confirmed") -> dict:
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
