# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, "src")
sys.path.insert(0, "web")
print("importing web_app...", flush=True)
import web_app
print("IMPORT OK", flush=True)
import param_parser
print("param_parser:", param_parser.__file__, flush=True)
from pipeline import _build_derived_params
p,_,_,_ = _build_derived_params("17x17方形燃料组件，264根UO2燃料棒，富集度4.5%，栅距1.26cm，24根导向管，8根Ag-In-Cd控制棒，16根可燃毒物棒Gd2O3含量8wt%，活性高度365.76cm，温度600K，算k-eff", llm_available=False)
print("lattice_size=", p.get("lattice_size"), "geom=", p.get("geometry_type"), flush=True)
