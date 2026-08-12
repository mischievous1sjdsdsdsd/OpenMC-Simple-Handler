# Ask the LIVE /api/parse (uses same _build_derived_params path) for the params
$body = '{"query":"17x17方形燃料组件，264根UO2燃料棒，富集度4.5%，栅距1.26cm，24根导向管，8根Ag-In-Cd控制棒，16根可燃毒物棒Gd2O3含量8wt%，活性高度365.76cm，温度600K，算k-eff","want_image":false}'
$resp = Invoke-WebRequest -Uri http://127.0.0.1:5000/api/parse -Method POST -Body $body -ContentType 'application/json' -TimeoutSec 60 -UseBasicParsing
$d = $resp.Content | ConvertFrom-Json
$p = $d.params
Write-Host "LIVE parse -> geometry_type:" $p.geometry_type "lattice_type:" $p.lattice_type "lattice_size:" $p.lattice_size "n_pins:" $p.n_pins "r_clad_out:" $p.r_clad_out_cm
