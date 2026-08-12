# -*- coding: utf-8 -*-
"""Build the RAG corpus: rag_documents.jsonl.

Sources merged into one retrievable corpus (mirrors how the reference project
canonicalizes/merges data):
  - case_library.db  -> one doc per case (NL query + params + k_eff + interp)
  - open_benchmarks.jsonl -> benchmark "similar case" docs
  - built-in OpenMC API + reactor-physics knowledge docs (for script gen + analysis)

Runs on host (stdlib only).
"""
import json, sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent          # build/
ROOT = HERE.parent                               # project root
DB = ROOT / "data" / "case_library.db"
BENCH = ROOT / "data" / "open_benchmarks.jsonl"
OUT = ROOT / "data" / "rag_documents.jsonl"

def pct(e):
    return f"{e*100:g}%" if e is not None else "?"

def case_docs():
    docs = []
    conn = sqlite3.connect(DB); conn.row_factory = sqlite3.Row
    for r in conn.execute("SELECT * FROM cases"):
        p = dict(r)
        text = (f"{p['query_nl']}\n"
                f"参数: 燃料{p['fuel']} 富集度{p['enrichment']} 慢化剂{p['moderator']} "
                f"包壳{p['clad']} 栅距{p['pitch_cm']}cm 温度{p['temp_K']}K "
                f"水密度{p['water_density']}g/cm3\n"
                f"结果: k-eff={p['k_eff']} ± {p['k_std']} "
                f"(无限栅元,反射边界,无泄漏)\n"
                f"来源: {p['citation']}")
        crit = "超临界(k>1)" if p['k_eff'] and p['k_eff']>1 else ("临界" if p['k_eff'] and abs(p['k_eff']-1)<0.001 else "次临界")
        docs.append({"id": p["case_id"], "type": "case", "text": text,
                     "metadata": {"k_eff": p["k_eff"], "enrichment": p["enrichment"],
                                  "pitch_cm": p["pitch_cm"], "temp_K": p["temp_K"],
                                  "criticality": crit, "source": p["source"]}})
    conn.close()
    return docs

def benchmark_docs():
    docs = []
    if not BENCH.exists(): return docs
    for line in BENCH.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip(): continue
        d = json.loads(line)
        text = (f"{d.get('query_nl','')}\n基准: {d.get('citation','')}\n"
                f"配置: {d.get('fuel','UO2')} {d.get('enrichment')} 富集度, "
                f"{d.get('moderator','H2O')}慢化, 栅距{d.get('pitch_cm')}cm, "
                f"{d.get('temp_K')}K\n说明: {d.get('description','')}")
        docs.append({"id": d["case_id"], "type": "benchmark", "text": text,
                     "metadata": {"confidence": d.get("confidence"),
                                  "citation": d.get("citation","")}})
    return docs

KNOWLEDGE = [
 {"id":"api_materials","type":"api","text":
  "OpenMC材料定义: material=openmc.Material(name=...); material.add_nuclide('U235',0.045)按原子分数; "
  "material.set_density('g/cm3',10.0); material.temperature=600(开尔文); "
  "material.add_s_alpha_beta('c_H_in_H2O')添加热散射S(a,b)。"
  "PWR UO2燃料: U235+U238(富集度)+O16,密度10g/cm3,热散射c_U_in_UO2和c_O_in_UO2。"
  "轻水: H1*2+O16,热散射c_H_in_H2O。Zr包壳: Zr90/91/92/94/96天然丰度,密度6.5g/cm3。"},
 {"id":"api_geometry","type":"api","text":
  "OpenMC几何: openmc.ZCylinder(r=半径)定义圆柱面; openmc.XPlane(x0=,boundary_type='reflective')定义反射边界; "
  "区域用布尔运算: -surf表示内侧,+surf表示外侧,&表示与。"
  "方形pin cell: 燃料区=-燃料外圆柱, 间隙=+燃料外&-包壳内, 包壳=+包壳内&-包壳外, "
  "水=+包壳外&在方形边界内。openmc.Cell(fill=材料,region=区域),openmc.Universe(cells=...)。"},
 {"id":"api_settings","type":"api","text":
  "OpenMC设置: settings=openmc.Settings(); settings.batches=50(总批); settings.inactive=20(非活跃批); "
  "settings.particles=10000(每批粒子); settings.temperature={'method':'interpolation'}多温度插值; "
  "settings.source=openmc.IndependentSource(space=openmc.stats.Box(...,only_fissionable=True))。"
  "运行: model=openmc.Model(geometry,materials,settings); sp_path=model.run(); "
  "sp=openmc.StatePoint(sp_path); k=sp.k_combined(或sp.keff); k[0]均值k[1]标准差。"},
 {"id":"phys_keff","type":"physics","text":
  "k-eff(有效增殖因数): k<1次临界,k≈1临界,k>1超临界。"
  "无限栅元(反射边界)计算的是k_inf(无泄漏),通常>1;真实有限堆因泄漏降至~1.0。"
  "MC不确定度: 标准差反映统计噪声,通常10-200pcm(1pcm=1e-5)。"
  "临界判定: |k-1|<2σ视为临界,k-1>2σ超临界,k-1<-2σ次临界。"},
 {"id":"phys_moderation","type":"physics","text":
  "慢化效应: 轻水慢化中子,U-238共振吸收需中子充分慢化到热能(0.025eV)。"
  "栅距越大->水越多->慢化越充分->k先升后降(存在最佳H/U比)。"
  "欠慢化(栅距小/水少)k低;过慢化(栅距大/水多)中子被H1吸收过多k也降。"
  "水密度下降(升温)等效慢化减少,k下降(慢化负反馈)。"},
 {"id":"phys_doppler","type":"physics","text":
  "多普勒效应: 燃料温度升高->U-238共振吸收峰多普勒展宽->逃脱共振几率下降->k下降。"
  "多普勒系数约-2~-3 pcm/K(负反馈,固有安全)。"
  "温度反馈=多普勒+慢化(密度)反馈,均为负,保证反应堆温度稳定。"
  "富集度效应: U-235越多->易裂变核素多->k升高,但边际递减。"},
 {"id":"phys_pwr_params","type":"physics","text":
  "典型PWR pin cell参数: 燃料芯块半径0.4096cm,包壳内径0.418cm,外径0.475cm,栅距1.26cm。"
  "UO2密度10g/cm3,富集度2-5%,Zr包壳6.5g/cm3。"
  "热态(600K)轻水密度~0.66g/cm3(PWR压力15.5MPa),冷态(300K)~1.0g/cm3。"
  "4.5%UO2无限栅元600K k_inf约1.35-1.40。"},
]

def main():
    docs = case_docs() + benchmark_docs() + KNOWLEDGE
    with open(OUT, "w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    by_type = {}
    for d in docs: by_type[d["type"]] = by_type.get(d["type"],0)+1
    print(f"rag_documents.jsonl built: {len(docs)} docs")
    for t,n in by_type.items(): print(f"  {t}: {n}")
    print(f"  -> {OUT}")

if __name__ == "__main__":
    main()
