import os
import json
from pathlib import Path
import requests
import pandas as pd
from dotenv import load_dotenv
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# =========================================================
# CONFIG
# =========================================================
PROJECT_DIR = Path(r"")  # insert your file path here
DATA_DIR = PROJECT_DIR / "data"

OUT_CSV = DATA_DIR / "inventory_tracker.csv"
OUT_HTML = PROJECT_DIR / "index.html"

KEEP_LAST_WEEKS = 520          # ~10 years
REGIME_THRESHOLD_MB = 1.0     # analyst threshold

SERIES = {
    "crude_inventory_kb": "PET.WCESTUS1.W",  # weekly, thousand barrels
    "brent_weekly": "PET.RBRTE.W",            # weekly average USD/bbl
}

# =========================================================
# HELPERS
# =========================================================
def ensure_dirs():
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def get_api_key() -> str:
    load_dotenv()
    key = os.getenv("EIA_API_KEY")
    if not key:
        raise ValueError("EIA_API_KEY not found in .env")
    return key


def fetch_eia_series(series_id: str, api_key: str) -> pd.DataFrame:
    url = f"https://api.eia.gov/v2/seriesid/{series_id}?api_key={api_key}"
    r = requests.get(url, timeout=30)
    r.raise_for_status()

    rows = r.json()["response"]["data"]
    df = pd.DataFrame(rows)

    df["date"] = pd.to_datetime(df["period"])
    return df[["date", "value"]].sort_values("date")


def classify_regime(avg4: float) -> str:
    if avg4 < -REGIME_THRESHOLD_MB:
        return "Tightening"
    if avg4 > REGIME_THRESHOLD_MB:
        return "Loosening"
    return "Neutral"


# =========================================================
# MAIN PIPELINE
# =========================================================
def main():
    ensure_dirs()
    api_key = get_api_key()

    # -----------------------------
    # 1) FETCH DATA
    # -----------------------------
    inv_kb = fetch_eia_series(SERIES["crude_inventory_kb"], api_key)
    brent_w = fetch_eia_series(SERIES["brent_weekly"], api_key)

    # -----------------------------
    # 2) CLEAN & CONVERT UNITS
    # -----------------------------
    inv_kb = inv_kb.rename(columns={"value": "crude_inventory_kb"})
    inv_kb["crude_inventory_mb"] = inv_kb["crude_inventory_kb"] / 1000.0

    brent_w = brent_w.rename(columns={"value": "weekly_avg_brent_price_usd_bbl"})

    # -----------------------------
    # 3) MERGE WEEKLY DATA
    # -----------------------------
    df = pd.merge(
        inv_kb[["date", "crude_inventory_mb"]],
        brent_w[["date", "weekly_avg_brent_price_usd_bbl"]],
        on="date",
        how="inner"
    ).sort_values("date")

    # -----------------------------
    # 4) ANALYST METRICS
    # -----------------------------
    df["weekly_inventory_change_mb"] = df["crude_inventory_mb"].diff()
    df["inventory_4wk_avg_change_mb"] = (
        df["weekly_inventory_change_mb"].rolling(4).mean()
    )

    df["weekly_brent_change_usd_bbl"] = (
        df["weekly_avg_brent_price_usd_bbl"].diff()
    )

    df["market_regime"] = df["inventory_4wk_avg_change_mb"].apply(classify_regime)

    df = df.dropna().reset_index(drop=True)
    if len(df) > KEEP_LAST_WEEKS:
        df = df.tail(KEEP_LAST_WEEKS).reset_index(drop=True)

    # -----------------------------
    # 5) SAVE CSV (DEMO DATASET)
    # -----------------------------
    df.to_csv(OUT_CSV, index=False)

    # -----------------------------
    # 6) BUILD DASHBOARD
    # -----------------------------
    df["date_str"] = df["date"].dt.strftime("%Y-%m-%d")

    fig = make_subplots(
        rows=3, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.08,
        subplot_titles=[
            "US Commercial Crude Inventories (Level, mb)",
            "Weekly Inventory Change (Draw / Build, mb)",
            "Brent Weekly Average & Inventory Regime"
        ],
        specs=[[{}], [{}], [{"secondary_y": True}]]
    )

    # Panel 1
    fig.add_trace(
        go.Scatter(
            x=df["date_str"], y=df["crude_inventory_mb"],
            mode="lines",
            name="Crude inventories (mb)"
        ),
        row=1, col=1
    )

    # Panel 2
    fig.add_trace(
        go.Bar(
            x=df["date_str"], y=df["weekly_inventory_change_mb"],
            name="Weekly change (mb)"
        ),
        row=2, col=1
    )

    # Panel 3 (dual axis)
    fig.add_trace(
        go.Scatter(
            x=df["date_str"],
            y=df["weekly_avg_brent_price_usd_bbl"],
            name="Brent weekly average (USD/bbl)",
            mode="lines"
        ),
        row=3, col=1, secondary_y=False
    )

    fig.add_trace(
        go.Scatter(
            x=df["date_str"],
            y=df["inventory_4wk_avg_change_mb"],
            name="4-week average inventories change (mb)",
            mode="lines"
        ),
        row=3, col=1, secondary_y=True
    )

    fig.update_layout(
        height=950,
        title="Inventory & Brent Linkage Dashboard",
        hovermode="x unified"
    )

    fig.update_xaxes(
        showspikes=True,
        spikemode="across",
        spikesnap="cursor",
        spikedash="dot"
    )

    # -----------------------------
    # 7) EMBED ANALYST COMMENTARY
    # -----------------------------
    payload = df[
        [
            "date_str",
            "crude_inventory_mb",
            "weekly_inventory_change_mb",
            "inventory_4wk_avg_change_mb",
            "weekly_avg_brent_price_usd_bbl",
            "weekly_brent_change_usd_bbl",
            "market_regime",
        ]
    ].to_dict(orient="records")

    html = f"""
<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8"/>
  <script src="https://cdn.plot.ly/plotly-2.30.0.min.js"></script>
  <style>
    body {{ font-family: Arial, sans-serif; margin: 24px; }}
    #chart {{ height: 950px; }}
    #commentary {{
      margin-top: 16px;
      padding: 14px;
      border: 1px solid #ddd;
      border-radius: 10px;
      background: #fafafa;
      white-space: pre-line;
    }}
  </style>
</head>
<body>

<h2>Inventory & Brent Weekly Analysis</h2>
<div id="chart"></div>
<div id="commentary">Hover over the chart to see analyst commentary.</div>

<script>
  const fig = {fig.to_json()};
  const rows = {json.dumps(payload)};
  const TH = {REGIME_THRESHOLD_MB};

  const map = {{}};
  rows.forEach(r => map[r.date_str] = r);

  Plotly.newPlot("chart", fig.data, fig.layout, {{responsive: true}});

  function commentary(d) {{
    const r = map[d];
    if (!r) return "";

    let align = "";
    if (r.market_regime === "Tightening" && r.weekly_brent_change_usd_bbl < 0)
      align = "Tight inventories but weaker Brent suggests macro or demand headwinds.";
    else if (r.market_regime === "Loosening" && r.weekly_brent_change_usd_bbl > 0)
      align = "Looser inventories but stronger Brent suggests supply risk or global tightness.";
    else
      align = "Price action broadly aligns with inventory signals.";

    return (
      "Weekly Analyst Snapshot — " + d + "\\n\\n" +
      "• Crude inventories: " + r.crude_inventory_mb.toFixed(1) + " mb\\n" +
      "• Weekly inventories change: " + r.weekly_inventory_change_mb.toFixed(2) + " mb\\n" +
      "• 4-week average inventories change: " + r.inventory_4wk_avg_change_mb.toFixed(2) + " mb\\n" +
      "• Regime: " + r.market_regime + "\\n\\n" +
      "• Brent weekly average: " + r.weekly_avg_brent_price_usd_bbl.toFixed(2) +
      " USD/bbl (" + r.weekly_brent_change_usd_bbl.toFixed(2) + " WoW)\\n\\n" +
      align + "\\n\\n" +
      "Next checks:\\n" +
      "1) Refinery runs & exports\\n" +
      "2) Product inventories & cracks\\n" +
      "3) OPEC+ & outage headlines"
    );
  }}

  const last = rows[rows.length - 1].date_str;
  document.getElementById("commentary").textContent = commentary(last);

  document.getElementById("chart").on("plotly_hover", e => {{
    document.getElementById("commentary").textContent = commentary(e.points[0].x);
  }});
</script>

</body>
</html>
"""

    OUT_HTML.write_text(html, encoding="utf-8")

    # -----------------------------
    # 8) CONSOLE SUMMARY
    # -----------------------------
    last = df.iloc[-1]
    print(f"CSV saved: {OUT_CSV}")
    print(f"Dashboard saved: {OUT_HTML}")
    print(
        f"Latest week {last['date'].date()} | "
        f"Inv change {last['weekly_inventory_change_mb']:+.2f} mb | "
        f"Regime {last['market_regime']} | "
        f"Brent {last['weekly_avg_brent_price_usd_bbl']:.2f} USD/bbl"
    )


if __name__ == "__main__":
    main()

