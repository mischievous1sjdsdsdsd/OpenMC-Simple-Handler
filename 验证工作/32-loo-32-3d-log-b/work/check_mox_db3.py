import json
# Check grid_results.jsonl for any MOX entries
n=0
for line in open(r"C:\Users\86177\Downloads\grid_results.jsonl", encoding="utf-8"):
    d = json.loads(line.strip())
    if d.get("fuel")=="MOX" or d.get("tag","").startswith("mox"):
        n+=1
        print("MOX jsonl:", "pu=",d.get("enrichment"),"pitch=",d.get("pitch_cm"),"T=",d.get("temp_K"),"k=",d.get("k_eff"),"status=",d.get("status"),"batches=",d.get("batches"))
print("jsonl MOX total:", n)
print()
# Check the partial truth file
print("mox_truth_partial.jsonl:")
for line in open(r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\work\remote\mox_truth_partial.jsonl", encoding="utf-8"):
    print(" ", line.strip())
