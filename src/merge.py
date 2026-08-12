"""merge.py — deterministic merge of regex + LLM extraction results.

Merge protocol (the heart of "清晰内容正则 + 模糊内容LLM"):

  regex_high fields:  regex is authoritative.  LLM may only FILL a field
                      that regex missed; it can never override a regex hit.
  llm_low fields:     regex is tried first (reliable when it matches).  If
                      regex returned a value it wins.  If regex missed, the
                      LLM value is accepted.  If both missed -> MISSING.

The LLM is triggered when ANY llm_low field is MISSING after the regex pass.
This replaces the old ``_needs_llm`` narrow triggers that never fired for
Hcf003 (fuel_mass_g was never regex-extracted so the condition
``r_fuel is None and fuel_mass_g`` was always False).

Output: (merged_params, conflicts, llm_triggered, audit_notes)
"""
from schema import (REGISTRY, MISSING, LLM_LOW_FIELDS, is_missing,
                    REGEX_HIGH, LLM_LOW)


def needs_llm(raw_params):
    """Return True if any llm_low field is MISSING after regex extraction."""
    for f in LLM_LOW_FIELDS:
        if f not in raw_params or is_missing(raw_params[f]):
            return True
    return False


def merge(raw_params, llm_params=None, llm_available=True):
    """Merge regex raw_params with optional LLM params.

    raw_params   — output of regex_extractor (default-free)
    llm_params   — dict from llm_extractor, or None if LLM unavailable
    llm_available— whether the LLM backend exists (affects trigger reporting)

    Returns dict with keys:
      params    — merged field dict (MISSING where neither source provided)
      conflicts — list of {field, regex, llm} for conflicting regex_high hits
      llm_used  — bool
      notes     — list of human-readable merge notes
    """
    merged = dict(raw_params)
    conflicts = []
    notes = []
    llm_used = False

    trigger = needs_llm(raw_params)
    if trigger and llm_params is not None:
        llm_used = True
        for key, fd in REGISTRY.items():
            if key not in llm_params:
                continue
            llm_val = llm_params[key]
            if llm_val is None:
                continue  # LLM explicitly said "not in input"
            if fd.confidence == REGEX_HIGH:
                if key in raw_params and raw_params[key] != llm_val:
                    conflicts.append({
                        "field": key, "regex": raw_params[key],
                        "llm": llm_val, "resolution": "regex_wins"})
                    notes.append(f"{key}: regex={raw_params[key]} 与LLM={llm_val}"
                                 f" 冲突，正则优先")
                elif key not in raw_params:
                    # n_pins for a square/hex assembly: the LLM frequently
                    # mis-assigns it to the guide-tube count (e.g.
                    # "24根导向管" -> n_pins=24, which appears in the input
                    # so verify_evidence cannot catch it). The true fuel-rod
                    # count is lattice_size^2 minus guide/instrument tubes,
                    # derived downstream by geometry_spec / script_generator,
                    # so a raw LLM n_pins for an assembly is dropped
                    # (#n_pins-vs-guide-tubes). Regex-extracted counts (in
                    # raw_params) still win via the branch above; this only
                    # drops LLM fills, and only when an explicit lattice_size
                    # is present. (#n_pins-merge-guard: the original guard
                    # lived in the dead _llm_refine path; merge.merge() is the
                    # live path for natural-language queries.)
                    if (key == "n_pins"
                            and not is_missing(merged.get("lattice_size", MISSING))
                            and merged.get("lattice_size") is not None):
                        notes.append(
                            f"{key}: LLM={llm_val} 跳过(有lattice_size,真值下游推导)")
                        continue
                    merged[key] = llm_val
                    notes.append(f"{key}: LLM补={llm_val}")
            elif fd.confidence == LLM_LOW:
                if key not in raw_params or is_missing(raw_params.get(key)):
                    merged[key] = llm_val
                    notes.append(f"{key}: LLM补={llm_val}")
                # regex already found it -> regex wins, no override
    elif trigger and not llm_available:
        notes.append("LLM不可用，以下llm_low字段缺失: "
                     + ", ".join(f for f in LLM_LOW_FIELDS
                                 if f not in raw_params))

    # Replace MISSING sentinels for absent fields so downstream can use .get()
    for key in REGISTRY:
        if key not in merged:
            merged[key] = MISSING

    return {
        "params": merged,
        "conflicts": conflicts,
        "llm_used": llm_used,
        "notes": notes,
    }
