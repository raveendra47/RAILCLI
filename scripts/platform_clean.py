import math
import osmium
import pandas as pd

def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2)**2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2)**2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))

class PlatformOnlyExtractor(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.platforms = []

    def _process(self, obj, kind):
        tags = obj.tags
        if tags.get("railway") == "platform" or (
            tags.get("public_transport") == "platform" and tags.get("train") == "yes"
        ):
            if kind == "n" and obj.location.valid():
                lat, lon = obj.location.lat, obj.location.lon
            elif kind == "w":
                coords = [(n.lat, n.lon) for n in obj.nodes if n.location.valid()]
                if not coords:
                    return
                lat = sum(c[0] for c in coords) / len(coords)
                lon = sum(c[1] for c in coords) / len(coords)
            else:
                return
            self.platforms.append({"lat": lat, "lon": lon, "ref": tags.get("ref", "")})

    def node(self, n): self._process(n, "n")
    def way(self, w): self._process(w, "w")

# 1. Load your clean 9,183 stations
df = pd.read_csv("clean_indian_railways_stations.csv")
stations = df.to_dict("records")
for st in stations:
    st["refs"] = set()
    st["unnumbered"] = 0

# 2. Extract all railway platforms from the all-India PBF
print("Extracting railway platforms from PBF...")
ext = PlatformOnlyExtractor()
ext.apply_file(r"D:\Downloads\india-261231.osm.pbf", locations=True)  # <-- update path if needed

# 3. Match each platform to the nearest clean IR station (650m for stations, 350m for halts)
for plat in ext.platforms:
    best_st = None
    best_dist = 650.0
    for st in stations:
        max_r = 350.0 if st["type"] == "halt" else 650.0
        # Quick bounding-box pre-filter (~0.007 deg) for fast execution
        if abs(plat["lat"] - st["lat"]) > 0.007 or abs(plat["lon"] - st["lon"]) > 0.007:
            continue
        d = haversine_m(plat["lat"], plat["lon"], st["lat"], st["lon"])
        if d < min(best_dist, max_r):
            best_dist = d
            best_st = st

    if best_st:
        if plat["ref"]:
            for p in str(plat["ref"]).replace("/", ";").replace(",", ";").split(";"):
                if p.strip():
                    best_st["refs"].add(p.strip())
        else:
            best_st["unnumbered"] += 1

# 4. Update counts and save final CSV
for st in stations:
    calc = len(st["refs"]) + st["unnumbered"]
    prev = st["estimated_platforms"] if pd.notna(st["estimated_platforms"]) else 0
    final_count = max(calc, int(prev))
    st["estimated_platforms"] = final_count if final_count > 0 else None
    if st["refs"]:
        st["platform_numbers"] = ";".join(sorted(st["refs"]))

out_df = pd.DataFrame(stations).drop(columns=["refs", "unnumbered"])
out_df.to_csv("clean_indian_railways_stations.csv", index=False)

print(f"Stations with platform counts now: {out_df['estimated_platforms'].notna().sum()}")
print("\nUpdated Top 15 stations:")
print(out_df.dropna(subset=["estimated_platforms"])
            .sort_values("estimated_platforms", ascending=False)
            [["station_code", "station_name", "operator", "estimated_platforms"]]
            .head(15))
