import io
import csv
import pandas as pd
import streamlit as st
import folium
from folium import plugins
from branca.element import Template, MacroElement

st.set_page_config(page_title="Wardriving Map Builder", layout="wide")

# ---------- Robust loader (handles WigleWifi header + headerless rows) ----------
def sniff_wigle_format(raw_text: str):
    first_line = raw_text.splitlines()[0].strip() if raw_text else ""
    if first_line.startswith("WigleWifi-"):
        return "wigle_with_meta"
    return "headerless_or_unknown"

def load_wardrive_csv(uploaded_file) -> pd.DataFrame:
    raw = uploaded_file.getvalue().decode("utf-8", errors="ignore")
    fmt = sniff_wigle_format(raw)

    # Case 1: WigleWifi-1.6 meta line + header line
    if fmt == "wigle_with_meta":
        df = pd.read_csv(io.StringIO(raw), skiprows=1)
        # Expect columns like: MAC, SSID, AuthMode, FirstSeen, Channel, Frequency, RSSI, CurrentLatitude, CurrentLongitude, ...
        return df

    # Case 2: headerless rows (like gotchi.csv)
    # We'll parse with csv.reader and assign columns based on field count.
    rows = list(csv.reader(io.StringIO(raw)))
    if not rows:
        return pd.DataFrame()

    n = len(rows[0])

    # Common wigle-ish order:
    # MAC, SSID, AuthMode, FirstSeen, Channel, Frequency, RSSI, CurrentLatitude, CurrentLongitude, AltitudeMeters, AccuracyMeters, RCOIs, MfgrId, Type
    if n == 14:
        cols = ["MAC","SSID","AuthMode","FirstSeen","Channel","Frequency","RSSI",
                "CurrentLatitude","CurrentLongitude","AltitudeMeters","AccuracyMeters",
                "RCOIs","MfgrId","Type"]
    elif n == 13:
        # Often missing RCOIs; leaving MfgrId blank
        cols = ["MAC","SSID","AuthMode","FirstSeen","Channel","Frequency","RSSI",
                "CurrentLatitude","CurrentLongitude","AltitudeMeters","AccuracyMeters",
                "MfgrId","Type"]
    elif n == 12:
        cols = ["MAC","SSID","AuthMode","FirstSeen","Channel","Frequency","RSSI",
                "CurrentLatitude","CurrentLongitude","AltitudeMeters","AccuracyMeters",
                "Type"]
    else:
        # Fallback: create generic columns and try to map the first 11 known ones if possible
        cols = [f"col_{i}" for i in range(n)]

    df = pd.DataFrame(rows, columns=cols)

    # Normalize if we used generic columns
    # (Optional: you can add smarter mapping here if you see other formats)
    return df

def normalize_df(df: pd.DataFrame, source_name: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()

    # Standardize column presence
    needed = ["MAC","SSID","AuthMode","FirstSeen","Channel","Frequency","RSSI",
              "CurrentLatitude","CurrentLongitude","AltitudeMeters","AccuracyMeters","Type"]
    for c in needed:
        if c not in df.columns:
            df[c] = pd.NA

    df["SourceFile"] = source_name

    # Clean types
    df["Type"] = df["Type"].fillna("").astype(str).str.upper()
    df = df[df["Type"].eq("WIFI")].copy()  # keep WIFI rows

    df["SSID"] = df["SSID"].fillna("").astype(str)
    df["AuthMode"] = df["AuthMode"].fillna("").astype(str)
    df["MAC"] = df["MAC"].fillna("").astype(str)

    # Numeric conversions (safe)
    for c in ["Channel","Frequency","RSSI","CurrentLatitude","CurrentLongitude","AltitudeMeters","AccuracyMeters"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    return df

def rssi_radius(rssi: float) -> float:
    # RSSI is negative; stronger => larger
    if pd.isna(rssi):
        rssi = -90
    r = (100 + float(rssi)) / 7.0  # -100 -> 0, -30 -> 10
    return max(3.5, min(12, r))

def build_map(df_all: pd.DataFrame, filters: dict) -> folium.Map:
    df = df_all.copy()

    # Apply filters
    if filters["auth_modes"]:
        df = df[df["AuthMode"].isin(filters["auth_modes"])]

    if filters["channels"]:
        df = df[df["Channel"].round().isin(filters["channels"])]

    df = df[df["RSSI"] >= filters["min_rssi"]]

    # Aggregate by MAC so each AP appears once
    agg = (df.groupby("MAC", dropna=False)
             .agg(
                 SSID=("SSID", lambda s: s.dropna().iloc[0] if len(s.dropna()) else ""),
                 AuthMode=("AuthMode", lambda s: s.dropna().iloc[0] if len(s.dropna()) else ""),
                 Channel=("Channel", "median"),
                 Frequency=("Frequency", "median"),
                 RSSI_max=("RSSI", "max"),
                 RSSI_min=("RSSI", "min"),
                 FirstSeen=("FirstSeen", "min"),
                 LastSeen=("FirstSeen", "max"),
                 Lat=("CurrentLatitude", "median"),
                 Lon=("CurrentLongitude", "median"),
                 Accuracy=("AccuracyMeters", "median"),
                 Sightings=("MAC", "size"),
                 Files=("SourceFile", lambda x: ", ".join(sorted(set([str(v) for v in x if pd.notna(v)])))),
             )
             .reset_index())

    # Drop rows without coordinates
    agg = agg.dropna(subset=["Lat","Lon"])
    if agg.empty:
        # Make a dummy map if no coords
        return folium.Map(location=[0,0], zoom_start=2, tiles="OpenStreetMap")

    center_lat = float(agg["Lat"].mean())
    center_lon = float(agg["Lon"].mean())

    m = folium.Map(location=[center_lat, center_lon], zoom_start=16, control_scale=True, tiles="OpenStreetMap")
    plugins.Fullscreen(position="topright").add_to(m)
    plugins.MeasureControl(position="topleft", primary_length_unit="meters").add_to(m)
    plugins.MiniMap(toggle_display=True).add_to(m)

    # Marker cluster
    marker_layer = folium.FeatureGroup(name="Wi-Fi APs", show=True)
    cluster = plugins.MarkerCluster(name="Clusters").add_to(marker_layer)

    for _, row in agg.iterrows():
        ssid = row["SSID"] if row["SSID"] else "<hidden/blank>"
        mac = row["MAC"]
        auth = row["AuthMode"]
        ch = int(round(row["Channel"])) if pd.notna(row["Channel"]) else None
        freq = int(round(row["Frequency"])) if pd.notna(row["Frequency"]) else None
        rssi_max = int(row["RSSI_max"]) if pd.notna(row["RSSI_max"]) else None
        rssi_min = int(row["RSSI_min"]) if pd.notna(row["RSSI_min"]) else None
        first_seen = str(row["FirstSeen"])
        last_seen = str(row["LastSeen"])
        acc = float(row["Accuracy"]) if pd.notna(row["Accuracy"]) else None
        sightings = int(row["Sightings"])
        files = row["Files"]
        lat = float(row["Lat"])
        lon = float(row["Lon"])

        popup_html = f"""
        <div style="font-family: Arial; font-size: 13px; line-height: 1.35;">
          <b>SSID:</b> {ssid}<br/>
          <b>MAC (BSSID):</b> {mac}<br/>
          <b>Auth:</b> {auth}<br/>
          <b>Channel:</b> {ch} &nbsp;&nbsp; <b>Freq:</b> {freq} MHz<br/>
          <b>RSSI max:</b> {rssi_max} dBm &nbsp;&nbsp; <b>RSSI min:</b> {rssi_min} dBm<br/>
          <b>First seen:</b> {first_seen}<br/>
          <b>Last seen:</b> {last_seen}<br/>
          <b>Sightings:</b> {sightings}<br/>
          <b>GPS accuracy:</b> {acc} m<br/>
          <b>Source file(s):</b> {files}
        </div>
        """
        popup = folium.Popup(popup_html, max_width=420)

        folium.CircleMarker(
            location=[lat, lon],
            radius=rssi_radius(rssi_max if rssi_max is not None else -90),
            fill=True,
            fill_opacity=0.7,
            weight=1,
            popup=popup,
            tooltip=f"{ssid}  |  {mac}",
            title=f"{ssid}  |  {mac}",  # used by Search
        ).add_to(cluster)

    marker_layer.add_to(m)

    # Heatmap (RSSI-weighted)
    hm_points = []
    for r in agg[["Lat","Lon","RSSI_max"]].dropna().itertuples(index=False):
        w = max(0.05, min(1.0, (100 + float(r.RSSI_max)) / 70.0))
        hm_points.append([float(r.Lat), float(r.Lon), w])

    heat_layer = folium.FeatureGroup(name="Heatmap (RSSI-weighted)", show=False)
    plugins.HeatMap(hm_points, radius=25, blur=18, min_opacity=0.2).add_to(heat_layer)
    heat_layer.add_to(m)

    # Summary overlay panel (based on filtered data)
    auth_counts = agg["AuthMode"].value_counts(dropna=False).to_dict()
    ch_counts = agg["Channel"].round().astype("Int64").value_counts().sort_index().to_dict()

    auth_lines = "".join([f"<div><b>{k}:</b> {v}</div>" for k, v in auth_counts.items()])
    ch_lines = "".join([f"<span style='display:inline-block; min-width: 40px;'><b>{k}:</b> {v}</span>" for k, v in ch_counts.items()])

    summary_html = f"""
    {{% macro html(this, kwargs) %}}
    <div style="
     position: fixed; bottom: 18px; left: 18px; z-index: 9999;
     background: rgba(255,255,255,0.92); padding: 12px;
     border-radius: 10px; box-shadow: 0 2px 12px rgba(0,0,0,0.18);
     font-family: Arial; font-size: 13px; max-width: 360px;">
      <div style="font-size:14px; font-weight:700; margin-bottom:8px;">Wardriving summary (filtered)</div>
      <div><b>Unique APs (MAC):</b> {agg.shape[0]}</div>
      <div style="margin-top:8px; font-weight:700;">Auth breakdown</div>
      {auth_lines}
      <div style="margin-top:8px; font-weight:700;">Channel counts</div>
      <div style="display:flex; flex-wrap:wrap; gap:8px;">{ch_lines}</div>
      <div style="margin-top:10px; color:#444;">
        Tip: use <b>Search</b> to jump to an SSID/MAC, then click it for details.
      </div>
    </div>
    {{% endmacro %}}
    """
    summary = MacroElement()
    summary._template = Template(summary_html)
    m.get_root().add_child(summary)

    # Search box (SSID/MAC)
    plugins.Search(
        layer=cluster,
        placeholder="Search SSID or MAC…",
        collapsed=False,
    ).add_to(m)

    folium.LayerControl(collapsed=True).add_to(m)
    return m


# ------------------ UI ------------------
st.title("Wardriving Map Builder (Multi-file GUI)")

uploaded_files = st.file_uploader(
    "Upload one or more wardriving CSV files (Bruce/WiGLE style or headerless rows)",
    type=["csv"],
    accept_multiple_files=True
)

if not uploaded_files:
    st.info("Upload CSV files to begin. Then you can filter and generate a combined interactive map.")
    st.stop()

dfs = []
for f in uploaded_files:
    try:
        df_raw = load_wardrive_csv(f)
        df = normalize_df(df_raw, f.name)
        if not df.empty:
            dfs.append(df)
    except Exception as e:
        st.warning(f"Failed to load {f.name}: {e}")

if not dfs:
    st.error("No valid WIFI rows found in uploaded files.")
    st.stop()

df_all = pd.concat(dfs, ignore_index=True)

# Sidebar filters
st.sidebar.header("Filters")
all_auth = sorted([a for a in df_all["AuthMode"].dropna().unique().tolist() if str(a).strip() != ""])
all_channels = sorted([int(x) for x in df_all["Channel"].dropna().round().unique().tolist()])

sel_auth = st.sidebar.multiselect("AuthMode", options=all_auth, default=all_auth)
sel_ch = st.sidebar.multiselect("Channel", options=all_channels, default=all_channels)

min_rssi = st.sidebar.slider("Min RSSI (dBm)", min_value=-100, max_value=-10, value=-95, step=1)

filters = {"auth_modes": sel_auth, "channels": sel_ch, "min_rssi": min_rssi}

# Build map
st.subheader("Preview (interactive)")
m = build_map(df_all, filters)

# Render in Streamlit
try:
    from streamlit_folium import st_folium
    st_folium(m, width=1200, height=700)
except Exception:
    st.write("Preview unavailable (streamlit-folium missing). You can still download the HTML below.")

# Export HTML
html_bytes = m.get_root().render().encode("utf-8")
st.download_button(
    label="Download offline HTML map",
    data=html_bytes,
    file_name="combined_wardriving_map.html",
    mime="text/html"
)

with st.expander("Show data summary table (first 200 rows)"):
    st.dataframe(df_all.head(200))
