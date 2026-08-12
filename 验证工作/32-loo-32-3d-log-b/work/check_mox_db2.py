import sqlite3
db = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\openmc-smart-simulator-完整学习包\01-数据库与数据清洗\case_library.db"
c = sqlite3.connect(db)
for fuel in ["UO2","MOX"]:
    r = c.execute("SELECT MIN(enrichment),MAX(enrichment),MIN(pitch_cm),MAX(pitch_cm),MIN(temp_K),MAX(temp_K),COUNT(*) FROM cases WHERE fuel=?", (fuel,)).fetchone()
    print("%s: enr[%.4f,%.4f] pitch[%.2f,%.2f] T[%d,%d] n=%d" % (fuel, r[0],r[1],r[2],r[3],r[4],r[5],r[6]))
# grid_results.jsonl MOX entries
import json
n_mox_jsonl = 0
for line in open(r"C:\Users\86177\Downloads\grid_results.jsonl", encoding="utf-8"):
    d = json.loads(line.strip())
    if d.get("fuel")=="MOX" or d.get("tag","").startswith("mox"):
        n_mox_jsonl += 1
        print("jsonl MOX:", d.get("enrichment"), d.get("pitch_cm"), d.get("temp_K"), d.get("k_eff"), d.get("status"))
print("jsonl MOX total:", n_mox_jsonl)
