# 13. Demo script (10 minute)

Gate (3) aur sailab (4) ke qadam 28 December 2026 ko live app par chala kar dekhe gaye. Jo line **"..."** mein hai woh
examiner ko bolni hai. Numbers us din ke hain; demo ke din screen wala number bolein.

## Demo se 30 minute pehle

1. Laptop charger par, sleep band, net on.
2. PowerShell:
   ```powershell
   cd D:\SCADA\IBCP-SCADA
   docker compose up -d --no-build aquavision scheduler frontend
   ```
3. `http://localhost:3000` par login karein, phir **Predictions** ek dafa khol lein. API start hone ke
   baad pehli dafa taqreeban 30 second lagte hain, phir foran khulta hai.
4. **Soft OT** page: **Latest day** dabayein. "Showing" column mein har station **Official** ho; nahi to
   **Reset all to official** dabayein.
5. Browser tabs pehle se khol lein: Overview, Predictions, Flood Map, Soft OT.

## Demo

### 1. Overview (1 minute)
- System status, mean WAI, open alerts, "Data as of".
- "The badges show how old each source is. IRSA posts nothing on weekends and holidays, and FFD's
  last bulletin was 15 October, so the system says DELAYED or STALE instead of hiding it."

### 2. Predictions → Forecasts (2 minute)
- Ek row Tarbela ki, ek kisi barrage ki.
- "Every number names its method. A model is shown only where it beats 'no change' on official
  readings. Otherwise we show today's flow and say so."
- **Predicted vs Actual** tab: "Every forecast is written to an append-only ledger before the day
  arrives. The database refuses to edit or delete it."

### 3. Soft OT: gate band karna (3 minute)
Soft OT page par **Latest day**, phir **Taunsa Barrage** kholein.
1. Gate slider **5%** par, "Set gate to 5%", phir **Next 15 minutes** (screen foran badalti hai, save
   hone mein chand second lagte hain).
2. Dekhne ki cheez: "Water released" official se kam ho jata hai, farq saath likha hota hai. 28 December
   ke din par 25,788 → 12,500 cusecs. Gate ek dafa mein zyada se zyada 7.5% hilta hai.
3. **Alerts** page: `OT_SCENARIO` alert khud ban gaya.
4. "The PLC does not jump to the setpoint; it moves at a real gate's speed, and every command is in
   the audit table." (Page ke neeche "Technical details" mein command log hai.)
5. **Jam the gate**, phir **Next 15 minutes**: `OT_INTERLOCK` alert. "The interlock freezes the gate and
   raises its own alert. The official IRSA alert is untouched."
6. **Back to official**: dono alerts khud band.

**Gate kholna dikhana ho to sirf Chashma par**, us ke paas jama paani hai aur outflow barhta hai. Baqi
barrages par na karein. Woh paani jama nahi karte: jitna darya se aaye aur nehron se
bache, us se zyada nikal nahi sakta. Examiner pooche to yehi jawab hai, aur yeh system ki khoobi hai.

### 4. Soft OT: sailab aur map (2 minute)
Station **RTU-NOWSHERA** (Kabul), Soft OT ki list se.
1. **Add flood water** do dafa. Har click +80,000 cusecs, yani taqreeban 172,000. Khatre ki had 150,000 hai.
2. **Flood Map**: side list mein **Peshawar** aata hai. Us par click karein, map wahan zoom ho jata hai.
   "Soft OT scenario" ka label bhi aata hai.
3. "This is a what-if. The label says scenario, and none of it enters the forecasts or the WAI."
4. Station par wapas ja kar **Back to official**.

### 5. Band karna (1 minute)
- "What we know is weak, we show: 14-day forecasts have few checked days, the barrages have only
  months of official data, and a new model must win on the live ledger before we install it."

## Mushkil sawal

| Sawal | Jawab |
|---|---|
| Yeh PLC asli hai? | "No hardware. The PLC and RTU are software. Levels and flows are official IRSA/FFD readings, replayed day by day." |
| Gate % kahan se aaya? | "Derived from the official outflow. IRSA does not publish gate openings." |
| Model ka R² kya hai? | "0.90 for Tarbela at 3 days on its hold-out. But R² is not our test. The barrage models learned GloFAS, a model product, so their R² says little about official flow. Our test is error against 'no change' on IRSA readings." |
| Zyada tar jagah "No change" kyun? | "In winter the flow barely changes, so 'no change' is hard to beat. Showing a worse model as AI would be dishonest." |
| XGBoost kahan jeeta? | "Tarbela at 3 days, Kabul at 3 and 7 days, on official days since 22 July 2026." |
| Flood Map ka % kya hai? | "The chance that flow reaches the station's highest 10% in the next 7 days. It is not the chance of a flood. Flood warnings come from each station's warning and danger limits." |
| American data? | "Not used in any number on screen." |
| Data purana kyun hai? | "IRSA posts each day's PDF around 1 pm on working days; weekend files come together on Monday. The page shows the report date and the last fetch." |

## Agar kuch kharab ho

- **Page khaali ya ghoom raha hai:** net dekhein. Database cloud mein hai, net ke baghair kuch nahi khulega.
- **Soft OT ke button par error:** 10 second ruk kar dobara dabayein.
- **App nahi khul rahi:** upar wali `docker compose up` command dobara.
- **Phone ka hotspot** tayyar rakhein, aur is demo ke screenshots bhi.
