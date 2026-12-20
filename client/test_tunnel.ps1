# Test Cloudflare Tunnel + Access + relay token, reading client/config.ini.
# Usage (PowerShell, from project root):  .\client\test_tunnel.ps1
# No token needs to be typed or pasted; values come from config.ini.
$ErrorActionPreference = "Stop"
$iniPath = Join-Path $PSScriptRoot "config.ini"
if (-not (Test-Path $iniPath)) { Write-Host "config.ini not found next to this script. Copy config.example.ini to config.ini and fill it first."; exit 1 }
$cfg = @{}
foreach ($line in Get-Content $iniPath -Encoding UTF8) {
    if ($line -match '^\s*([^#;=]+?)\s*=\s*(.*?)\s*$') { $cfg[$Matches[1].Trim()] = $Matches[2].Trim() }
}
$url = $cfg["url"]; $cfId = $cfg["cf_access_client_id"]; $cfSecret = $cfg["cf_access_client_secret"]; $relay = $cfg["relay_token"]
foreach ($pair in @(@("url",$url),@("cf_access_client_id",$cfId),@("cf_access_client_secret",$cfSecret),@("relay_token",$relay))) {
    if (-not $pair[1]) { Write-Host ("config.ini missing: " + $pair[0]); exit 1 }
}
$headers = @{ "CF-Access-Client-Id" = $cfId; "CF-Access-Client-Secret" = $cfSecret; "X-Relay-Token" = $relay }
Write-Host ("GET " + $url)
try {
    $resp = Invoke-WebRequest -Uri $url -Headers $headers -UseBasicParsing -MaximumRedirection 0 -TimeoutSec 15
    $code = [int]$resp.StatusCode; $body = $resp.Content
} catch {
    $r = $_.Exception.Response
    if ($null -eq $r) { Write-Host ("Network error: " + $_.Exception.Message); Write-Host "Check: cloudflared running on PVE? DNS for the hostname pointing at the tunnel?"; exit 1 }
    $code = [int]$r.StatusCode
    $reader = New-Object System.IO.StreamReader($r.GetResponseStream()); $body = $reader.ReadToEnd()
}
Write-Host ("HTTP " + $code)
if ($code -eq 200 -and $body.TrimStart().StartsWith("{")) {
    $data = $body | ConvertFrom-Json
    Write-Host "OK: Tunnel + Access + relay token all passed."
    $data | ConvertTo-Json -Depth 5
} elseif ($code -eq 401) {
    Write-Host "401 = reached the VM collector, but X-Relay-Token is wrong. Compare relay_token in config.ini with ~/.turmo-token on the VM."
} elseif ($code -eq 403) {
    Write-Host "403 = Cloudflare Access rejected the service token. Check: policy Action is 'Service Auth' (not Allow), Include = Service Token = this token, and the secret was not refreshed after copying."
} elseif ($code -ge 300 -and $code -lt 400) {
    Write-Host "Redirect = Access is treating this as a human login. The policy Action is probably Allow; change it to Service Auth with Include = Service Token."
} else {
    Write-Host "Unexpected response, first 500 chars:"
    Write-Host $body.Substring(0, [Math]::Min(500, $body.Length))
}
