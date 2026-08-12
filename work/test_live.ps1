# test the LIVE server's /api/cad + STL download
$body = '{"query":"17x17方形燃料组件，264根UO2燃料棒，富集度4.5%，栅距1.26cm，24根导向管，8根Ag-In-Cd控制棒，16根可燃毒物棒Gd2O3含量8wt%，活性高度365.76cm，温度600K，算k-eff"}'
$resp = Invoke-WebRequest -Uri http://127.0.0.1:5000/api/cad -Method POST -Body $body -ContentType 'application/json' -TimeoutSec 30 -UseBasicParsing
$d = $resp.Content | ConvertFrom-Json
Write-Host "CAD ok:" $d.ok "sig:" $d.sig
Write-Host "color_map bands:" $d.color_map.Count
$d.color_map | ForEach-Object { Write-Host ("  " + $_.label + " r<=" + $_.r_max) }
$stlUrl = $d.files.stl.url
Write-Host "STL url:" $stlUrl
$stl = Invoke-WebRequest -Uri ("http://127.0.0.1:5000" + $stlUrl) -TimeoutSec 30 -UseBasicParsing
Write-Host "STL download bytes:" $stl.RawContent.Length
