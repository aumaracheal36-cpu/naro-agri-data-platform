# Milestone 4 — Indicators and Power BI Dashboard

Covers examination parts (d) indicators and (e) dashboard design.
Files: `sql/05_indicators.sql`, `powerbi/measures.dax`, `powerbi/naro_theme.json`,
`powerbi/wireframes/*.png`.

---

# PART 1 — Indicators in SQL

Run `sql/05_indicators.sql` in Workbench (NARO ETL connection) with the lightning bolt.
It creates six **views** (saved queries) and then runs one query per indicator. Each view is
defined once and used by both Workbench and Power BI.

| # | Indicator | View / query | Decision it supports |
|---|---|---|---|
| IND-1 | Crop yield by district, crop and season (kg/ha, area-weighted) | `vw_yield_district_crop_season` | Where to target extension services, improved seed and inputs |
| IND-2 | Total production by district and season (tonnes) | same view | Food-security planning, storage and transport needs |
| IND-3 | Week-on-week market-price change (%) | `vw_price_weekly_change` (uses `LAG()`) | Early warning of shortages or gluts; when farmers should sell |
| IND-4 | Price volatility and spread between districts | IND-4 query, `vw_price_monthly` | Market-information messages; where traders can move produce |
| IND-5 | Seasonal rainfall and temperature vs. yield | `vw_district_season_climate` | Drought / climate-risk advice and planting calendars |
| IND-6 | Data freshness: offline-sync delay by district | `vw_data_freshness` | Where to invest in connectivity or officer support |
| IND-7 | Farmer profile: farmers, female share, age, farm size | `vw_farmer_profile` | Gender-responsive programmes; targeting smallholders |

### Key results

| Indicator | Finding |
|---|---|
| IND-1 maize yield | Masaka 1,843 kg/ha (+6.8 % vs national 1,725), Mbale +3.5 %, Mbarara +0.5 %, Wakiso −1.6 %, **Gulu 1,593 (−7.6 %)**. Gulu has the lowest yield for 7 of the 8 crops (for sweet potatoes the lowest is Wakiso) |
| IND-2 production | 9,342 t across all crops and seasons; banana (2,825 t) and cassava (2,387 t) dominate by weight |
| IND-3 price shocks | The largest weekly jumps are about +40 %, e.g. groundnuts in Mbarara 3,580 → 5,015 UGX/kg (18 Jun 2025) |
| IND-4 volatility | All crops vary by 11–13 % (maize highest at 12.5 %). Mbale is the cheapest market for every crop; Wakiso the dearest for 7 of 8 (Gulu for maize) |
| IND-4 trend | January to December 2025: banana +3.4 %, groundnuts +2.6 %, maize −2.0 % |
| IND-5 climate | In 2025 seasonal rainfall ranged from 1,148 mm (Wakiso 2025B) to 1,489 mm (Mbarara 2025B). With only 10 district-seasons, no strong rainfall–yield relationship can be claimed |
| IND-6 freshness | Gulu mobile prices take 2.9 days on average (max 14.5) and 37 % arrive more than 3 days late; Wakiso 0.4 days (max 2.3) |
| IND-7 farmers | 100 farmers per district; 50 % female overall (Mbale highest at 56 %); average farm 4.1 ha |

---

# PART 2 — Building the dashboard in Power BI Desktop (step by step)

Before you start, the MySQL server must be running (open Workbench and connect once), and you
need **MySQL Connector/NET** installed.

## Step 1 — Turn on map visuals (one time)

1. Open **Power BI Desktop**.
2. **File → Options and settings → Options**.
3. Under **GLOBAL**, click **Security**. Tick **"Use Map and Filled Map visuals"**. Click **OK**.
4. Close and reopen Power BI Desktop.

## Step 2 — Connect to MySQL

1. **Home → Get data → More…**
2. In the search box type **MySQL**, choose **MySQL database**, click **Connect**.
3. **Server:** `localhost`   **Database:** `naro_dw`   → **OK**.
4. In the login window, click **Database** on the left (not Windows):
   - User name: `naro_bi`
   - Password: `ReadOnlyBI2026!`
   - Click **Connect**.
   *(If a message about encryption appears, click OK. This is a local connection.)*
5. The **Navigator** opens. Tick these **13** items:
   `dim_crop`, `dim_date`, `dim_district`, `dim_farm`, `dim_farmer`,
   `fact_market_price`, `fact_production`, `fact_weather`,
   `etl_dq_log`, `etl_dq_summary`, `etl_load_audit`,
   `vw_district_season_climate`
   (12 tables + 1 view; do not tick the other views).
6. Click **Transform Data** (not Load).

Using `naro_bi` means the dashboard can only **read** the warehouse (least privilege).

## Step 3 — Tidy the tables in Power Query

The Power Query window opens. The list of tables (queries) is on the left.

1. **Rename every table** so the names match the DAX measures. If a table is called
   `naro_dw dim_crop`, right-click it, choose **Rename**, and type `dim_crop`. Do this for all 13.
   (If they already have plain names, skip this.)
2. Click **dim_farm**. Find the column **location**, right-click its header, and choose **Remove**.
   (It is a MySQL map point that Power BI does not need; latitude and longitude are used instead.)
3. Click **dim_date** and check that the **full_date** column shows a calendar icon (Date type). If
   not, click the icon on its header and choose **Date**.
4. **Home → Close & Apply**. Wait for the tables to load.

## Step 4 — Set up the relationships (model)

1. Click the **Model view** icon (third icon on the far left; it looks like three connected boxes).
2. **Home → Manage relationships**. Power BI may have guessed some relationships.
   **Select each one and click Delete** until the list is empty. We will create exactly the right ones.
3. Click **New…** and create these **11 relationships**, one at a time. For each one: choose the
   first table and click its column, choose the second table and click its column, set
   **Cardinality: Many to one (\*:1)** and **Cross filter direction: Single**, tick
   **Make this relationship active**, then click **OK**.

| # | First table [column] (many) | Second table [column] (one) |
|---|---|---|
| 1 | dim_farm [district_id] | dim_district [district_id] |
| 2 | dim_farmer [district_id] | dim_district [district_id] |
| 3 | fact_market_price [district_id] | dim_district [district_id] |
| 4 | fact_weather [district_id] | dim_district [district_id] |
| 5 | fact_production [farm_id] | dim_farm [farm_id] |
| 6 | fact_production [crop_id] | dim_crop [crop_id] |
| 7 | fact_market_price [crop_id] | dim_crop [crop_id] |
| 8 | fact_market_price [date_key] | dim_date [date_key] |
| 9 | fact_weather [date_key] | dim_date [date_key] |
| 10 | vw_district_season_climate [district_id] | dim_district [district_id] |
| 11 | vw_district_season_climate [crop_name] | dim_crop [crop_name] |

4. Click **Close**. In the model diagram, `dim_district`, `dim_crop` and `dim_date` now connect
   to the fact tables with "1 → \*" lines. The `etl_` tables stay unconnected; they are only used
   on the data-quality page.

**Why production connects to district through `dim_farm`:** a direct link would give Power BI two
paths from district to production (direct, and via the farm), which it cannot allow. Going through
the farm keeps one path and still lets the farm's soil type and farming system filter production.

## Step 5 — Prepare the columns

1. Go to **Table view** (second icon on the left) or use the **Data** pane on the right.
2. **Mark the calendar:** click the table **dim_date**, then **Table tools → Mark as date table**
   → choose **full_date** → **OK**. (This makes the week-on-week price measure work.)
3. **Map columns:** in **dim_farm**, click the column **latitude**, then
   **Column tools → Data category → Latitude**. Click **longitude**, then **Data category → Longitude**.
4. **Sort month names:** in **dim_date**, click **month_name**, then **Column tools → Sort by
   column → month**.

## Step 6 — Add the measures (calculations)

Open `powerbi/measures.dax` in Notepad. For **each** measure:

1. In the **Data** pane, click the table given as its "home table" (e.g. `fact_production`).
2. **Home → New measure**.
3. In the formula bar at the top, delete the placeholder text, paste the measure, and press **Enter**.
4. With the new measure still selected, set the format on the **Measure tools** ribbon, as written
   above the measure in the file (Whole number, Percentage, …).

There are 27 measures. When done, each table in the Data pane shows them with a calculator icon.

## Step 7 — Apply the NARO colour theme

**View → Themes → Browse for themes** → choose `powerbi/naro_theme.json`.

## Step 8 — Build the five pages

Open the five pictures in `powerbi/wireframes/`: they show where each visual goes.

**How to add any visual:** click an empty part of the page → click the visual type in the
**Visualizations** pane → drag fields from the **Data** pane into the boxes shown under the
visual (X-axis, Y-axis, Legend, Values…) → drag the corners to resize.
**Slicer:** choose the Slicer visual and drag one field into **Field**.
**Card:** choose the Card visual and drag one measure into **Fields**.
Rename the page tabs at the bottom (double-click "Page 1").

### Page 1 — Overview (for policy makers)

| Visual | Fields |
|---|---|
| Text box (title) | "NARO Agricultural Dashboard – Overview" |
| Slicer | fact_production[season] |
| Slicer | dim_crop[crop_name]. In Format → Slicer settings, choose **Single select**, then click **Maize** |
| 5 Cards | Farmers · Female Farmers % · Farms · Total Production (t) · Yield (kg/ha) |
| Map | Latitude: dim_farm[latitude] · Longitude: dim_farm[longitude] · Legend: dim_district[district_name] · Bubble size: dim_farm[farm_area_ha] |
| Clustered bar chart | Y-axis: dim_district[district_name] · X-axis: Yield vs National % |
| Table | dim_district[district_name], Farmers, Total Production (t), Yield (kg/ha), Avg Price (UGX/kg), Avg Sync Delay (days) |

### Page 2 — Production and yield

| Visual | Fields |
|---|---|
| Slicers | fact_production[season] · dim_district[district_name] · dim_crop[crop_name] |
| 4 Cards | Total Production (t) · Area Planted (ha) · Yield (kg/ha) · National Yield (kg/ha) |
| Matrix | Rows: dim_district[district_name] · Columns: dim_crop[crop_name] · Values: Yield (kg/ha). Then in **Values**, click the arrow next to Yield → **Conditional formatting → Background color** → OK (heat map) |
| Clustered column chart | X-axis: fact_production[season] · Y-axis: Total Production (t) · Legend: dim_district[district_name] |
| Bar chart | Y-axis: dim_farm[soil_type] · X-axis: Yield (kg/ha) |
| Bar chart | Y-axis: dim_farm[farming_system] · X-axis: Yield (kg/ha) |

### Page 3 — Market prices

| Visual | Fields |
|---|---|
| Slicer | dim_crop[crop_name], **Single select** (start with Maize) |
| Slicer | dim_district[district_name] |
| 5 Cards | Latest Price (UGX/kg) · Price Change WoW % · Price Change in Period % · Price Volatility % · Price Spread (UGX/kg) |
| Line chart | X-axis: dim_date[full_date]. Click the arrow next to it and choose **full_date** (not Date Hierarchy) · Y-axis: Avg Price (UGX/kg) · Legend: dim_district[district_name] |
| Clustered column chart | X-axis: dim_district[district_name] · Y-axis: Avg Price (UGX/kg). Sort: … → Sort axis → Avg Price, descending |
| Table | dim_date[full_date] (not hierarchy), dim_district[district_name], Avg Price (UGX/kg), Price Previous Week, Price Change WoW %. Sort by Price Change WoW % (click the column header). Optional: Conditional formatting → Icons on Price Change WoW % |

### Page 4 — Weather and climate risk

| Visual | Fields |
|---|---|
| Slicers | dim_district[district_name] · dim_crop[crop_name] |
| 3 Cards | Rainfall (mm) · Avg Temperature (C) · Avg Humidity (%) |
| Line chart | X-axis: dim_date[month_label] · Y-axis: Rainfall (mm) · Legend: dim_district[district_name] |
| Line and clustered column chart | X-axis: dim_date[month_label] · Column y-axis: Rainfall (mm) · Line y-axis: Avg Temperature (C) |
| Scatter chart | X-axis: vw_district_season_climate[season_rainfall_mm] (set to **Don't summarize**) · Y-axis: vw_district_season_climate[yield_kg_per_ha] (Don't summarize) · Legend: dim_district[district_name] · Values: vw_district_season_climate[season] |

### Page 5 — Data quality and operations (for NARO analysts)

| Visual | Fields |
|---|---|
| 5 Cards | Rows Received · Acceptance Rate % · Rows Rejected · Values Fixed or Nullified · Last Data Load |
| Stacked bar chart | Y-axis: etl_dq_summary[table_name] · X-axis: rows_rejected, values_fixed, values_nullified (Sum) |
| Clustered bar chart | Y-axis: dim_district[district_name] · X-axis: Avg Sync Delay (days), Max Sync Delay (days) |
| Donut chart | Legend: fact_market_price[ingestion_path] · Values: Price Reports |
| Table | etl_dq_log: table_name, record_id, rule_id, severity, column_name, bad_value, new_value, message. In the **Filters** pane for this visual: rule_id → **Basic filtering → Select all**, then untick **PRD-11** (hides the 568 season warnings) |

## Step 9 — Row-level security (each district sees only its own data)

1. **Modeling → Manage roles → + New**.
2. Name the role `Officer - Gulu`.
3. Under **Select tables**, click **dim_district**, then click **Switch to DAX editor** and type:
   ```
   [district_name] = "Gulu"
   ```
4. Still in the same role, click **etl_dq_log** and enter `FALSE()`. Do the same for
   **etl_dq_summary**. District officers do not see the data-quality detail.
5. Click **Save**. Repeat for **Officer - Masaka**, **Officer - Mbale**, **Officer - Mbarara** and
   **Officer - Wakiso** (change the name in quotes).
6. Create one more role, **National viewer**, with **no filters** (policy makers and analysts).

**Test it:** **Modeling → View as** → tick **Officer - Gulu** → **OK**. Every page now shows only
Gulu, and the page-5 table is empty. A yellow bar says "Now viewing as: Officer - Gulu".
📸 Screenshot this. Click **Stop viewing** to return.

Because the filter is on `dim_district`, it flows through the relationships to farms, farmers,
production, prices, weather and the climate view, so one rule protects every table.

*In the Azure design, the five static roles become one dynamic role: a table mapping each
officer's email to a district, with the filter `[email] = USERPRINCIPALNAME()`, and roles assigned
to Entra ID groups in the Power BI Service.*

## Step 10 — Save and collect evidence

1. **File → Save as** → `powerbi\NARO_Dashboard.pbix`.
2. Screenshot each page (`m4_page1_overview.png` … `m4_page5_quality.png`) and the "View as
   Officer - Gulu" screen (`m4_rls_gulu.png`) into `docs\screenshots\`.
3. Commit in GitHub Desktop: `Milestone 4: indicators, Power BI dashboard and RLS`.

(Publishing to the Power BI Service needs a paid Pro licence, so the `.pbix` file and screenshots
are submitted instead. Desktop's "View as" demonstrates the security.)

## Check your numbers

If your visuals show these values, the model is built correctly.

| Where | Selection | Expected |
|---|---|---|
| Page 1 cards | Crop = Maize, all seasons | Farmers **500** · Female **50.0 %** · Farms **579** · Production **531.3 t** · Yield **1,725 kg/ha** |
| Page 1 bar | Crop = Maize | Masaka **+6.8 %**, Mbale +3.5 %, Mbarara +0.5 %, Wakiso −1.6 %, Gulu **−7.6 %** |
| Page 1 | Crop = Maize, season 2025A | Yield **1,739 kg/ha** |
| Page 2 card | No crop selected | Total Production **9,342.2 t** |
| Page 3 cards | Crop = Maize, all districts | Latest price **1,271** · Period change **−2.3 %** · Volatility **12.5 %** · Spread **269** (exactly 268.9) |
| Page 3 column | Crop = Maize | Gulu 1,418 · Wakiso 1,384 · Mbarara 1,319 · Masaka 1,245 · Mbale 1,149 |
| Page 4 cards | No selection | Rainfall **13,577 mm** · Avg temperature **26.7 °C** |
| Page 4 | District = Gulu | Rainfall **2,689 mm** |
| Page 5 cards | — | Received **5,063** · Acceptance **99.90 %** · Rejected **5** · Fixed/nullified **9** |
| Page 5 bar | — | Gulu avg sync delay **2.89**, max **14.5**; Wakiso 0.39 / 2.3 |
| Page 5 donut | — | Mobile sync **52.5 %** |

## Troubleshooting

| Problem | Fix |
|---|---|
| "MySQL database" connector asks to install components | Install MySQL Connector/NET, restart Power BI |
| Access denied for user 'naro_bi' | Run `sql/04_create_bi_user.sql` as root; check the password |
| A measure is underlined red | A table or column name differs: rename the table (Step 3) or check spelling |
| Map is grey or missing | Step 1 (map setting), and you need internet for the map background |
| Production does not change when picking a district | Relationship 5 or 1 is missing or inactive (Step 4) |
| Price Change WoW % is blank | dim_date not marked as date table (Step 5.2), or the axis uses the Date Hierarchy instead of full_date |
| A relationship cannot be made active | An extra relationship already creates a second path. Delete everything not in the list of 11 |

---

# PART 3 — Dashboard design rationale (part e)

## Audiences and pages

| Page | Main audience | Questions it answers | Decisions it supports |
|---|---|---|---|
| 1 Overview | Policy makers, NARO management | How many farmers do we reach? Which districts are above or below national yield? | Allocating budget and extension staff to under-performing districts (e.g. Gulu, −7.6 % for maize) |
| 2 Production | District agricultural officers, agronomists | Which crops do best where? Does soil or farming system matter? | Recommending crops and practices per district; planning seed and fertiliser distribution |
| 3 Prices | Field officers, farmers (via officers), market-information services | Is the price rising or falling? Where is it highest? | Advising farmers when and where to sell; alerting on sudden jumps (+40 % weeks) that may signal shortages |
| 4 Weather | Agronomists, policy makers | How much rain fell this season? Is it linked to yield? | Climate-risk warnings, planting-date advice, targeting drought support |
| 5 Data quality | NARO data team | Is the data complete and fresh? Which districts lag? | Retraining officers, fixing rejected records, investing in connectivity (Gulu waits up to 14 days) |

## Visual design choices

| Choice | Reason |
|---|---|
| Cards at the top of every page | The key number is seen first, before the detail (overview, then detail) |
| Bar chart of **% vs national** instead of raw yield | Shows immediately which districts are above (positive) or below (negative) average |
| Heat-map matrix for district × crop yield | 40 numbers become readable at a glance; the weakest cells stand out |
| Line chart for prices over time | Trends and sudden changes over 52 weeks are easiest to see as lines |
| Single-select crop slicer on the prices page | Averaging coffee (≈ 9,000 UGX/kg) with cassava (≈ 1,000) would be meaningless |
| Map of farms | Geospatial data becomes visible; officers see where registered farms cluster |
| Scatter for rainfall vs yield | The right chart for testing whether two measures move together |
| Consistent colours (NARO theme) | The same district keeps the same colour on every page |
| Area-weighted yield | Large farms count in proportion to their area; a plain average would overweight small plots |

## Limitations

- Weather data covers 2025 only (three readings per month), so the rainfall–yield analysis has just
  10 district-season points. It shows the method; conclusions need more seasons.
- Under row-level security, "national" yield for a district officer equals their own district,
  because RLS hides the other districts. A pre-calculated national figure in SQL would fix this.
- Power BI Desktop refreshes on demand. In the Azure design, the Power BI Service refreshes daily
  after the pipeline finishes.
