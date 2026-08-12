import sqlite3, os
cands = [
    r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\openmc-smart-simulator-完整学习包\01-数据库与数据清洗\case_library.db",
    r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\openmc-smart-simulator-完整学习包\06-技能包\assets\case_library.db",
]
db = next((c for c in cands if os.path.exists(c)), None)
print("DB:", db)
if db:
    c = sqlite3.connect(db)
    n = c.execute("SELECT COUNT(*) FROM cases WHERE source LIKE 'openmc%' AND fuel='UO2'").fetchone()[0]
    print("UO2 openmc rows:", n)
    r = c.execute("SELECT k_eff, k_std FROM cases WHERE source LIKE 'openmc%' AND fuel='UO2' AND ROUND(enrichment,4)=ROUND(0.045,4) AND ROUND(pitch_cm,3)=ROUND(1.26,3) AND ROUND(temp_K,0)=600").fetchone()
    print("4.5%/1.26/600K:", r)
