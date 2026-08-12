# -*- coding: utf-8 -*-
import sys
sys.path.insert(0,"src"); sys.path.insert(0,"model"); sys.path.insert(0,"web")
from pipeline import _build_derived_params
Q = "17x17方形燃料组件，264根UO2燃料棒，富集度4.5%，栅距1.26cm，24根导向管，8根Ag-In-Cd控制棒，16根可燃毒物棒Gd2O3含量8wt%，活性高度365.76cm，温度600K，算k-eff"
# test BOTH llm_available paths
for la in (False, True):
    try:
        p,_,_,_ = _build_derived_params(Q, llm_available=la)
        import cad_generator as cg
        print("llm_available=%s -> sig=%s geom=%s lat=%s lsize=%s" % (
            la, cg.geom_sig(p), p.get("geometry_type"), p.get("lattice_type"), p.get("lattice_size")))
    except Exception as e:
        print("llm_available=%s -> ERROR %s" % (la, e))
