$body = '{"query":"17x17方形燃料组件，264根UO2燃料棒，富集度4.5%，栅距1.26cm，24根导向管，8根Ag-In-Cd控制棒，16根可燃毒物棒Gd2O3含量8wt%，活性高度365.76cm，温度600K，算k-eff"}'
$resp = Invoke-WebRequest -Uri http://127.0.0.1:5000/api/cad -Method POST -Body $body -ContentType 'application/json' -TimeoutSec 60 -UseBasicParsing
$d = $resp.Content | ConvertFrom-Json
Write-Host "sig:" $d.sig "(expect 7eb3a176b12c)"
Write-Host "components:" $d.components
Write-Host "r_clad:" $d.r_clad_out_cm "(expect 0.475)"
Write-Host "color bands:" $d.color_map.Count
$stl = Invoke-WebRequest -Uri ("http://127.0.0.1:5000" + $d.files.stl.url) -TimeoutSec 60 -UseBasicParsing
Write-Host "STL bytes:" $stl.Content.Length "(expect ~5MB)"
