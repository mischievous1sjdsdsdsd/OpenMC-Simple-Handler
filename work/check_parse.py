# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, "src"); sys.path.insert(0, "model"); sys.path.insert(0, "web")
import param_parser
print("param_parser file:", param_parser.__file__)
# run the actual parse the web uses
from pipeline import _build_derived_params
Q = "17x17方形燃料组件，264根UO2燃料棒，富集度4.5%，栅距1.26cm，24根导向管，8根Ag-In-Cd控制棒，16根可燃毒物棒Gd2O3含量8wt%，活性高度365.76cm，温度600K，算k-eff"
p,_,_,_ = _build_derived_params(Q, llm_available=False)
print("geometry_type:", p.get("geometry_type"))
print("lattice_size:", p.get("lattice_size"))
print("n_pins:", p.get("n_pins"))
print("r_clad_out_cm:", p.get("r_clad_out_cm"))
print("n_guide_tubes:", p.get("n_guide_tubes"))
# also try plain parse_params
from param_parser import parse as pp
p2 = pp(Q)
print("--- plain parse ---")
print("lattice_size:", p2.get("lattice_size"), "n_pins:", p2.get("n_pins"))
