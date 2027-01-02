import json
import os
import sys
import time
import random
import re
from pathlib import Path
import cloudscraper
from bs4 import BeautifulSoup

def load_mappings():
    """Loads train URLs and Categories, stripping accidental whitespaces."""
    print("📂 Loading data mappings...")
    
    # 1. Load Train URLs
    train_map = {}
    with open("etrain_all_trains_list.json", "r", encoding="utf-8") as f:
        raw_trains = json.load(f)
        for t in raw_trains:
            t_num = str(t.get("train_number", "")).strip()
            if t_num:
                train_map[t_num] = {
                    "name": str(t.get("train_name", "")).strip(),
                    "url": str(t.get("url", "")).strip()
                }
                
    # 2. Load Categories
    categories_map = {}
    from src.paths import TRAINS_DIR as _TRAINS_DIR
    with open(Path(_TRAINS_DIR) / "categorized_trains.json", "r", encoding="utf-8") as f:
        raw_cats = json.load(f).get("categories", {})
        for cat, trains in raw_cats.items():
            clean_cat = cat.strip()
            # Clean train numbers too
            categories_map[clean_cat] = [str(t).strip() for t in trains]
            
    return train_map, categories_map

def scrape_category(category_name, train_numbers, train_map):
    """Scrapes timetables from etrain.info for a specific list of trains."""
    os.makedirs("timetables", exist_ok=True)
    clean_cat_name = category_name.replace(" ", "_").replace("/", "_")
    output_file = os.path.join("timetables", f"{clean_cat_name}.json")

    category_data = {}
    if os.path.exists(output_file):
        with open(output_file, "r", encoding="utf-8") as f:
            category_data = json.load(f)

    print(f"\n{'='*60}")
    print(f"🚂 Category: {category_name} | Total Trains: {len(train_numbers)} | Already Scraped: {len(category_data)}")
    print(f"{'='*60}")

    scraper = cloudscraper.create_scraper(
        browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True}
    )

    for i, t_num in enumerate(train_numbers):
        if t_num in category_data:
            continue

        train_info = train_map.get(t_num)
        if not train_info:
            print(f"   ⚠️ [{i+1}/{len(train_numbers)}] {t_num}: train info not found.")
            continue

        url = f"https://etrain.info/train/{t_num}/schedule"
        print(f"   ⏳ [{i+1}/{len(train_numbers)}] {t_num} ({train_info['name']})...", end=" ", flush=True)

        try:
            response = scraper.get(url, timeout=20)
            if response.status_code != 200:
                print(f"❌ HTTP {response.status_code}")
                continue

            soup = BeautifulSoup(response.text, 'html.parser')

            target_table = None
            for table in soup.find_all('table'):
                cls = table.get('class') or []
                if 'bx3_brl' in cls:
                    rows = table.find_all('tr')
                    if len(rows) > 1:
                        cells = rows[1].find_all('td')
                        if len(cells) >= 5:
                            target_table = table
                            break

            if target_table is None:
                print("❌ Table not found")
                continue

            route = []
            for row in target_table.find_all('tr')[1:]:
                cells = row.find_all('td')
                if len(cells) < 5:
                    continue

                code_small = cells[0].find('small')
                station_code = code_small.get_text(strip=True) if code_small else ""

                name_div = cells[2].find('div', class_='fixwelps')
                station_name = name_div.get_text(strip=True) if name_div else ""

                dist_div = cells[2].find('div', class_='fixw70')
                if dist_div:
                    dist_clean = re.sub(r'[^0-9]', '', dist_div.get_text(strip=True))
                else:
                    dist_clean = "0"
                distance = int(dist_clean) if dist_clean else 0

                timing_cell = cells[4]
                timing_divs = timing_cell.find_all('div', class_='nowrap')

                arrival_raw = timing_divs[0].get_text(strip=True) if len(timing_divs) > 0 else "-"
                departure_raw = timing_divs[1].get_text(strip=True) if len(timing_divs) > 1 else "-"

                arrival_time = "-" if 'source' in arrival_raw.lower() else arrival_raw
                departure_time = "-" if 'destination' in departure_raw.lower() else departure_raw

                day = "1"
                day_match = re.search(r'\(Day\s*(\d+)\)', arrival_raw + " " + departure_raw)
                if day_match:
                    day = day_match.group(1)

                route.append({
                    "station_code": station_code,
                    "station_name": station_name,
                    "arrival": arrival_time,
                    "departure": departure_time,
                    "halt": "-",
                    "distance_km": distance,
                    "day": day
                })

            if route:
                category_data[t_num] = {
                    "train_number": t_num,
                    "train_name": train_info['name'],
                    "origin": route[0]['station_name'],
                    "destination": route[-1]['station_name'],
                    "total_stations": len(route),
                    "route": route
                }
                print(f"✅ {len(route)} stations")
            else:
                print("❌ Empty route")

            if (i + 1) % 5 == 0:
                with open(output_file, "w", encoding="utf-8") as f:
                    json.dump(category_data, f, indent=4, ensure_ascii=False)

            time.sleep(random.uniform(2.0, 4.0))

        except Exception as e:
            print(f"❌ Error: {e}")
            time.sleep(5)

    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(category_data, f, indent=4, ensure_ascii=False)

    print(f"\n💾 Saved {len(category_data)} trains to {output_file}")

def main():
    train_map, categories_map = load_mappings()
    
    # Check for optional command line argument
    if len(sys.argv) > 1:
        target_arg = sys.argv[1].strip().lower()
        
        # Find matching category (case-insensitive)
        matched_cat = None
        for cat in categories_map.keys():
            if cat.lower() == target_arg:
                matched_cat = cat
                break
                
        if matched_cat:
            print(f"🎯 Target locked: Scraping ONLY '{matched_cat}'")
            scrape_category(matched_cat, categories_map[matched_cat], train_map)
        else:
            print(f"❌ Category '{sys.argv[1]}' not found.")
            print("Available categories:", ", ".join(categories_map.keys()))
    else:
        print("🌍 No category specified. Scraping ALL categories sequentially...")
        for cat, trains in categories_map.items():
            scrape_category(cat, trains, train_map)
            print("\n⏳ Cooling down for 10 seconds before next category...\n")
            time.sleep(10)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n🛑 SCRIPT PAUSED BY USER (Ctrl+C). Progress is safely saved!")