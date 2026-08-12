# -*- coding: utf-8 -*-
import sys
sys.path.insert(0,"src"); sys.path.insert(0,"model"); sys.path.insert(0,"web")
import web_app, importlib
importlib.reload(web_app) if hasattr(web_app,'__file__') else None
c = web_app.app.test_client()
Q = "17x17方形燃料组件，264根UO2燃料棒，富集度4.5%，栅距1.26cm，24根导向管，8根Ag-In-Cd控制棒，16根可燃毒物棒Gd2O3含量8wt%，活性高度365.76cm，温度600K，算k-eff"
d = c.post("/api/cad", json={"query": Q}).get_json()
print("FRESH:", d["sig"], d["components"])
print("FRESH geometry:", d["geometry_type"], d["lattice_type"], "r_clad:", d["r_clad_out_cm"])
import cad_generator as cg
print("cad_generator file:", cg.__file__)
