import pdfplumber
import pandas as pd
import json

pdf_path = r"C:\Users\phani\Downloads\CC_24_2025-ocr.pdf"
output_json_path = 'parsed_fare_tables.json'

all_tables_data = []

# Open the PDF file
with pdfplumber.open(pdf_path) as pdf:
    for page_number, page in enumerate(pdf.pages):
        # Extract tables from the page
        tables = page.extract_tables()
        
        for table_index, table in enumerate(tables):
            if table:
                # Assuming the first row is the header
                header = table[0]
                # The rest is the data
                data = table[1:]
                
                # Convert the table into a list of dictionaries
                df = pd.DataFrame(data, columns=header)
                
                # Clean up empty/newline characters from column names
                df.columns = [str(c).replace('\n', ' ').strip() if c else f"Col_{i}" for i, c in enumerate(df.columns)]
                
                # Convert the dataframe to a dictionary and append
                table_dict = {
                    "page_number": page_number + 1,
                    "table_index": table_index + 1,
                    "data": df.to_dict(orient="records")
                }
                all_tables_data.append(table_dict)

# Save the extracted tables into a JSON file
with open(output_json_path, 'w', encoding='utf-8') as f:
    json.dump(all_tables_data, f, indent=4, ensure_ascii=False)

print(f"Successfully extracted {len(all_tables_data)} tables and saved to {output_json_path}")