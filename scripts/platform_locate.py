import csv
import math
import osmium

def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2)**2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2)**2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))

def count_faces(ref_val):
    if not ref_val:
        return 1
    parts = [p.strip() for p in ref_val.replace('/', ';').replace(',', ';').split(';') if p.strip()]
    return len(parts) if parts else 1

class RailwayExtractor(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.stations = {}      # key: (type, id) -> dict
        self.platforms = []     # list of dicts with lat, lon, ref, faces
        self.stop_areas = []    # list of member lists

    def _get_center(self, obj, kind):
        if kind == 'n' and obj.location.valid():
            return obj.location.lat, obj.location.lon
        elif kind == 'w':
            coords = [(n.lat, n.lon) for n in obj.nodes if n.location.valid()]
            if coords:
                return sum(c[0] for c in coords) / len(coords), sum(c[1] for c in coords) / len(coords)
        return None, None

    def _process(self, obj, kind):
        tags = obj.tags
        rw = tags.get('railway')
        op = tags.get('operator', '')
        net = tags.get('network', '')

        # 1. Capture Indian Railways stations/halts (exclude Bangladesh Railway)
        if rw in ('station', 'halt') and 'Bangladesh' not in op and 'বাংলাদেশ' not in op:
            if net == 'IR' or op in ('IR', 'NFR', 'ECR', 'ER', 'SER', 'NFR Railway') or 'ref' in tags:
                lat, lon = self._get_center(obj, kind)
                if lat is not None:
                    self.stations[(kind, obj.id)] = {
                        'osm_id': f"{kind}{obj.id}",
                        'code': tags.get('ref', ''),
                        'name': tags.get('name:en') or tags.get('name', ''),
                        'type': rw,
                        'operator': op,
                        'lat': round(lat, 6),
                        'lon': round(lon, 6),
                        'direct_platforms': tags.get('platforms', ''),
                        'matched_refs': set(),
                        'unnumbered_platforms': 0
                    }

        # 2. Capture ONLY railway platforms (exclude bus stops)
        elif rw == 'platform' or (tags.get('public_transport') == 'platform' and tags.get('train') == 'yes'):
            lat, lon = self._get_center(obj, kind)
            if lat is not None:
                ref = tags.get('ref', '')
                self.platforms.append({
                    'osm_id': f"{kind}{obj.id}",
                    'lat': lat,
                    'lon': lon,
                    'ref': ref,
                    'faces': count_faces(ref)
                })

    def node(self, n): self._process(n, 'n')
    def way(self, w): self._process(w, 'w')

print("Extracting stations and railway platforms...")
ext = RailwayExtractor()
ext.apply_file(r"D:\Downloads\india-261231.osm.pbf", locations=True)

# Match each railway platform to its closest station within 400 meters
for plat in ext.platforms:
    best_st = None
    best_dist = 400.0
    for st in ext.stations.values():
        d = haversine_m(plat['lat'], plat['lon'], st['lat'], st['lon'])
        if d < best_dist:
            best_dist = d
            best_st = st
    if best_st:
        if plat['ref']:
            for p in plat['ref'].replace('/', ';').replace(',', ';').split(';'):
                if p.strip():
                    best_st['matched_refs'].add(p.strip())
        else:
            best_st['unnumbered_platforms'] += 1

out_file = "indian_stations_platforms.csv"
with open(out_file, "w", newline="", encoding="utf-8") as f:
    writer = csv.writer(f)
    writer.writerow(["station_code", "station_name", "type", "operator", "lat", "lon", "estimated_platforms", "platform_numbers"])
    for st in sorted(ext.stations.values(), key=lambda x: x['code'] or x['name']):
        if st['direct_platforms'].isdigit():
            total = int(st['direct_platforms'])
        elif st['matched_refs']:
            total = len(st['matched_refs']) + st['unnumbered_platforms']
        elif st['unnumbered_platforms'] > 0:
            total = st['unnumbered_platforms']
        else:
            total = ""  # No platform objects mapped in OSM for this station
        writer.writerow([
            st['code'], st['name'], st['type'], st['operator'],
            st['lat'], st['lon'], total, ";".join(sorted(st['matched_refs']))
        ])

print(f"Done! Saved {len(ext.stations)} stations and matched {len(ext.platforms)} railway platforms to {out_file}.")
