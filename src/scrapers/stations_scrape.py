import cloudscraper
from bs4 import BeautifulSoup
import json
import time
import re
import sys
import os
import random

class SingleLetterScraper:
    def __init__(self):
        self.base_url = "https://www.railyatri.in/stations"
        self.scraper = cloudscraper.create_scraper(
            browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True},
            delay=2
        )
        # Create a folder to store individual letter files
        self.data_folder = "scraped_data"
        os.makedirs(self.data_folder, exist_ok=True)
        
    def get_page_html(self, letter, page=1, retries=3):
        params = {'name': letter}
        if page > 1:
            params['page'] = page
            
        headers = {
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
            'Connection': 'keep-alive',
        }
        
        for attempt in range(retries):
            try:
                response = self.scraper.get(self.base_url, params=params, headers=headers, timeout=15)
                if response.status_code == 403 or "Checking your browser" in response.text:
                    print(f"   ⚠️ Cloudflare block detected. Waiting 15 seconds before retry...")
                    time.sleep(15)
                    continue 
                response.raise_for_status()
                return response.text
            except Exception as e:
                print(f"   ⚠️ Error on attempt {attempt + 1}: {e}")
                time.sleep(5)
        return None

    def get_max_page(self, soup):
        pagination_div = soup.find('div', class_='pagination')
        if not pagination_div: return 1
        page_links = pagination_div.find_all('a', href=re.compile(r'page=\d+'))
        if not page_links: return 1
        
        page_numbers = []
        for link in page_links:
            href = link.get('href', '')
            match = re.search(r'page=(\d+)', href)
            if match: 
                page_numbers.append(int(match.group(1)))
        return max(page_numbers) if page_numbers else 1

    def parse_stations(self, soup):
        stations = []
        table = soup.find('table', class_='stn-dir-list-tbl')
        if not table: return stations
        tbody = table.find('tbody')
        if not tbody: return stations
            
        for row in tbody.find_all('tr'):
            cols = row.find_all('td')
            if len(cols) >= 5:
                code = cols[0].get_text(strip=True)
                name_tag = cols[1].find('a')
                name = name_tag.get_text(strip=True) if name_tag else cols[1].get_text(strip=True)
                district = cols[2].get_text(strip=True)
                state = cols[3].get_text(strip=True)
                trains_count = cols[4].get_text(strip=True)
                
                stations.append({
                    "code": code, "name": name, "district": district,
                    "state": state, "trains_passing": int(trains_count) if trains_count.isdigit() else 0
                })
        return stations

    def scrape_and_save(self, letter):
        letter = letter.upper()
        print(f"🛡️ Starting SAFE scrape for Letter: {letter}")
        print("-" * 50)
        
        # 1. Fetch Page 1
        html = self.get_page_html(letter, page=1)
        if not html:
            print(f"❌ Failed to fetch page 1 for '{letter}'. Check VPN/Internet.")
            return
            
        soup = BeautifulSoup(html, 'html.parser')
        max_pages = self.get_max_page(soup)
        print(f"📄 Found {max_pages} page(s) for '{letter}'")
        
        all_stations = self.parse_stations(soup)
        print(f"✅ Extracted {len(all_stations)} stations from Page 1")
        
        # 2. Fetch remaining pages with human-like delays
        for page in range(2, max_pages + 1):
            time.sleep(random.uniform(2.5, 4.5)) # Random delay
            html = self.get_page_html(letter, page)
            if html:
                soup = BeautifulSoup(html, 'html.parser')
                page_stations = self.parse_stations(soup)
                all_stations.extend(page_stations)
                print(f"✅ Extracted {len(page_stations)} stations from Page {page}")
                
        # 3. Save to a specific file for this letter
        file_path = os.path.join(self.data_folder, f"stations_{letter}.json")
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(all_stations, f, indent=4, ensure_ascii=False)
            
        print(f"💾 Saved {len(all_stations)} stations to '{file_path}'")
        print("🎉 Done! You can now wait a few minutes and run the script for the next letter.")

if __name__ == "__main__":
    # Check if the user provided a letter as an argument
    if len(sys.argv) < 2:
        print("❌ Error: Please provide a letter to scrape.")
        print("💡 Usage: python scrape_letter.py A")
    else:
        target_letter = sys.argv[1]
        if len(target_letter) == 1 and target_letter.isalpha():
            scraper = SingleLetterScraper()
            scraper.scrape_and_save(target_letter)
        else:
            print("❌ Error: Please provide exactly ONE letter (A-Z).")