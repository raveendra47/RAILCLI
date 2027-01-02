import json
import os
import time
import random
import re
from pathlib import Path
import cloudscraper
from bs4 import BeautifulSoup

def scrape_railyatri_timetable(train_number, scraper):
    url = f"https://www.railyatri.in/time-table/{train_number}"
    
    try:
        response = scraper.get(url, timeout=20)
        if response.status_code != 200:
            return None
            
        soup = BeautifulSoup(response.text, 'html.parser')
        
        # Find the timetable table
        target_table = None
        for table in soup.find_all('table'):
            header_row = table.find('tr')
            if header_row:
                headers_text = [th.get_text(strip=True).lower() for th in header_row.find_all(['th', 'td'])]
                # Look for timetable table with 'station' header
                if any('station' in h for h in headers_text):
                    target_table = table
                    break
                    
        if not target_table:
            return None
            
        header_row = target_table.find('tr')
        header_cells = header_row.find_all(['th', 'td'])
        headers_text = [h.get_text(strip=True).lower() for h in header_cells]
        
        # Map columns dynamically
        col_map = {}
        for idx, text in enumerate(headers_text):
            if 'station' in text: 
                col_map['name'] = idx
            elif 'arr' in text: 
                col_map['arrival'] = idx
            elif 'dep' in text: 
                col_map['departure'] = idx
            elif 'halt' in text: 
                col_map['halt'] = idx
                
        timetable = []
        rows = target_table.find_all('tr')[1:]
        
        for row in rows:
            cols = row.find_all('td')
            if len(cols) >= 3:
                # --- ROBUST STATION NAME & CODE EXTRACTION ---
                name_td = cols[col_map.get('name', 0)]
                full_text = name_td.get_text(separator=' ', strip=True)
                
                code = ""
                name = full_text
                
                # Method 1: Look for code in parentheses like "New Delhi (NDLS)"
                paren_match = re.search(r'\(([A-Z]{2,5})\)', full_text)
                if paren_match:
                    code = paren_match.group(1)
                    name = full_text.replace(f"({code})", "").strip()
                else:
                    # Method 2: Look for HTML tags like <span> or <small> that might hold the code
                    code_tag = name_td.find('span') or name_td.find('small') or name_td.find('b')
                    if code_tag and re.match(r'^[A-Z]{2,5}$', code_tag.get_text(strip=True)):
                        code = code_tag.get_text(strip=True)
                        name = full_text.replace(code, "").strip()
                    else:
                        # Method 3: Look for a standalone uppercase word at the end
                        code_match = re.search(r'\b([A-Z]{2,5})\b$', full_text)
                        if code_match:
                            code = code_match.group(1)
                            name = full_text.replace(code, "").strip()
                
                # Clean up name
                name = re.sub(r'\s+', ' ', name).strip()
                
                # Get other columns safely
                def get_col(key):
                    idx = col_map.get(key)
                    if idx is not None and idx < len(cols):
                        return cols[idx].get_text(strip=True)
                    return "-"
                
                timetable.append({
                    "station_code": code,
                    "station_name": name,
                    "arrival": get_col('arrival'),
                    "departure": get_col('departure'),
                    "halt": get_col('halt'),
                    "distance_km": 0,
                    "day": "-"
                })
                
        return timetable
    except Exception as e:
        print(f"      [Error] {e}")
        return None

def main():
    input_file = str(Path(__file__).resolve().parents[2] / "data" / "processed" / "Trains" / "categorized_trains.json")
    output_dir = "railyatri_timetables"
    os.makedirs(output_dir, exist_ok=True)
    
    if not os.path.exists(input_file):
        print(f"❌ Error: {input_file} not found.")
        return
        
    with open(input_file, 'r', encoding='utf-8') as f:
        data = json.load(f)
        
    # Handle potential trailing spaces in keys
    categories = data.get('categories', data.get('categories ', {}))
    
    scraper = cloudscraper.create_scraper(
        browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True}
    )
    
    for category, train_numbers in categories.items():
        category = category.strip()
        # Clean train numbers
        train_numbers = [str(t).strip() for t in train_numbers if str(t).strip()]
        
        if not train_numbers:
            continue
            
        safe_cat_name = re.sub(r'[^\w\-_]', '_', category)
        output_file = os.path.join(output_dir, f"{safe_cat_name}_timetables.json")
        
        # Load existing progress
        category_data = []
        scraped_trains = set()
        if os.path.exists(output_file):
            with open(output_file, 'r', encoding='utf-8') as f:
                category_data = json.load(f)
                scraped_trains = {str(t.get('train_number', '')).strip() for t in category_data if isinstance(t, dict)}
            print(f"🔄 Resuming {category}: {len(scraped_trains)} already scraped.")
            
        print(f"\n{'='*60}")
        print(f"📂 Category: {category} | Total: {len(train_numbers)}")
        print(f"{'='*60}")
        
        for i, t_num in enumerate(train_numbers):
            if t_num in scraped_trains:
                continue
                
            print(f"[{i+1}/{len(train_numbers)}] {t_num}...", end=" ", flush=True)
            
            timetable = scrape_railyatri_timetable(t_num, scraper)
            
            if timetable:
                category_data.append({
                    "train_number": t_num,
                    "category": category,
                    "start_station": timetable[0]['station_name'],
                    "end_station": timetable[-1]['station_name'],
                    "total_stations": len(timetable),
                    "timetable": timetable
                })
                print(f"✅ ({len(timetable)} stations)")
            else:
                print("❌ Failed")
                
            # Save progress every 5 trains
            if (i + 1) % 5 == 0:
                with open(output_file, 'w', encoding='utf-8') as f:
                    json.dump(category_data, f, indent=4, ensure_ascii=False)
                    
            # Polite delay
            time.sleep(random.uniform(2.0, 4.0))
            
        # Final save for the category
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(category_data, f, indent=4, ensure_ascii=False)
            
        print(f"💾 Saved {category} to {output_file}")

if __name__ == "__main__":
    main()