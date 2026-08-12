# Phase 0: Depletion Chain Readiness & Verification

## Status: PASSED

## Date
2026-08-03

## Environment Confirmed

| Item | Status | Details |
|------|--------|---------|
| OpenMC version | OK | 0.15.3, MPI + Parallel HDF5 |
| openmc.deplete | OK | imports successfully |
| Cross-section lib | OK | ENDF/B-VIII.0 HDF5 |
| Chain file | OK | chain_casl_pwr.xml (228 nuclides, CASL PWR) |
| VM resources | Caution | 6 cores / 7.7GB RAM (~5.7GB free), 4GB swap |

## Key Finding: Chain File Selection

| Chain file | Nuclides | Load time | XS reading | Usable |
|------------|----------|-----------|------------|--------|
| chain_endf_b8.0.xml (full) | 3820 | 4.9s | reads 400+ h5, OOM | NO |
| chain_casl_pwr.xml (CASL) | 228 | 0.07s | fast | YES |

CASL PWR chain covers 37/38 key isotopes (only Am242m missing).

## API Notes (OpenMC 0.15.3)

- Use CoupledOperator (not deprecated Operator)
- get_keff() returns tuple: (times_array_sec, keff_array[n,2])
- get_times() returns array of days
- get_atoms(mat_id_str, nuc) returns tuple: (times_array_sec, atoms_array)
- Material volume must be set: fuel_mat.volume = V_fuel
- CECMIntegrator power is in Watts, timestep_units="d" for days

## Smoke Test Results

### k(burnup) curve (4.5% / 1.26cm / 600K / UO2)

| step | t (days) | burnup (GWd/t) | k_eff | k_std |
|------|----------|----------------|-------|-------|
| 0 BOL | 0 | 0.000 | 1.388863 | 0.003317 |
| 1 | 50 | 1.000 | 1.336675 | 0.002696 |
| 2 | 100 | 2.000 | 1.326348 | 0.002837 |
| 3 | 150 | 3.000 | 1.311044 | 0.002815 |

### BOL k cross-validation

| Source | k_eff |
|--------|-------|
| Depletion BOL (30b x 5k, rho=0.70) | 1.3889 +/- 0.0033 |
| Project grid_results (200b x 100k, rho=0.661) | 1.3834 +/- 0.0002 |

Delta 0.006, within 2-sigma. Water density diff explains small bias.

### Isotope evolution

- U235: 5.29e20 -> 4.80e20 (depleted 9.3%) OK
- Pu239: 0 -> 1.77e19 (built up from zero) OK
- Xe135: 0 -> 4.91e15 (equilibrium by step 1) OK
- Sm149: 0 -> 5.11e16 (gradual buildup) OK
- Fission products (Cs137, Sr90, Tc99): linear accumulation OK

### Runtime estimates (Phase 1)

- 30b x 5k: ~166s/step, ~55 min for 20 steps
- 50b x 10k: ~280s/step, ~93 min for 20 steps
- 7 anchors x 93 min = ~11 hours total (Phase 2)
