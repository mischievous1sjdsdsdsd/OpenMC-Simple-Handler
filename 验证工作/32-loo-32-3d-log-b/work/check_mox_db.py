import sqlite3
db = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\openmc-smart-simulator-完整学习包\01-数据库与数据清洗\case_library.db"
c = sqlite3.connect(db)
c.row_factory = sqlite3.Row
print("MOX rows:", c.execute("SELECT COUNT(*) FROM cases WHERE fuel='MOX'").fetchone()[0])
print("UO2 rows:", c.execute("SELECT COUNT(*) FROM cases WHERE fuel='UO2'").fetchone()[0])
print("\nMOX cases:")
for r in c.execute("SELECT case_id, enrichment, pitch_cm, temp_K, k_eff, k_std, source, runtime_s FROM cases WHERE fuel='MOX'"):
    print("  pu=%.3f pitch=%.2f T=%d k=%.5f std=%.6f src=%s rt=%s" % (
        r["enrichment"], r["pitch_cm"], r["temp_K"], r["k_eff"], r["k_std"], r["source"], r["runtime_s"]))
print("\nMOX enrichment range:", c.execute("SELECT MIN(enrichment), MAX(enrichment) FROM cases WHERE fuel='MOX'").fetchone())
print("UO2 enrichment range:", c.execute("SELECT MIN(enrichment), MAX(enrichment) FROM cases WHERE fuel='UO2'").fetchone())
print("UO2 pitch range:", c.execute("SELECT MIN(pitch_cm), MAX(pitch_cm) FROM cases WHERE fuel='UO2'").fetchone())
print("UO2 temp range:", c.execute("SELECT MIN(temp_K), MAX(temp_K) FROM cases WHERE fuel='UO2'").fetchone())
