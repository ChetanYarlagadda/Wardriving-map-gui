# Wardriving Map Builder (Multi-file GUI)

A Streamlit GUI that loads one or more wardriving CSV files (Bruce/WiGLE format or headerless rows),
merges them, and generates an interactive map where you can search/select SSIDs or MACs and view details.

## Features
- Upload multiple CSV files
- Supports WigleWifi header files and headerless rows
- Interactive map with clickable AP markers + details popup
- Search SSID/MAC
- Filters: Auth mode, channel, minimum RSSI
- Export offline HTML map

## Run locally
```bash
pip install -r requirements.txt
streamlit run wardrive_gui.py
