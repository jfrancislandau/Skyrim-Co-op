# Keep the router's port forwards for co-op pointing at this PC (the one that runs the server), through UPnP.
# On the host's PC tools\start-server.ps1 runs it; on the friend's, tools\friend-host.ps1 (Windows PowerShell 5.1, ASCII only).
#   pwsh -File tools\upnp.ps1          # check, and re-add any forward that is missing or points at an old LAN address
#   pwsh -File tools\upnp.ps1 -Check   # only report
#   pwsh -File tools\upnp.ps1 -Close   # remove the forwards this script made for this PC (Stop hosting on the friend's PC)
# Windows' own UPnP object (NATUPnP) finds no router on some PCs although the router answers; then the router is asked
# directly. A PC with a second internet connection (a phone's hotspot or USB sharing) asks the router on each one, and
# prints "second connection: <name>" when Windows may answer the other player through that one instead.
# A success prints "external address: <ip>", which friend-host.ps1 reads.
# The forwards: UDP+TCP 10578 (Skyrim Together server) and TCP 10579 (Mantella voice relay). A router reboot or a
# new DHCP address for this PC drops or strands them; tools\start-server.ps1 runs this every session.
param([switch]$Check, [switch]$Close)
$ErrorActionPreference = "Stop"

$want = @(
    @{ Port = 10578; Proto = "UDP"; Desc = "Skyrim Together server (UDP)" },
    @{ Port = 10578; Proto = "TCP"; Desc = "Skyrim Together server (TCP)" },
    @{ Port = 10579; Proto = "TCP"; Desc = "Mantella voice relay (TCP)" }
)

function Get-Cost($Route) { return $Route.RouteMetric + $Route.InterfaceMetric }   # Windows prefers the lowest
$routes = @(Get-NetRoute -DestinationPrefix 0.0.0.0/0 -ErrorAction SilentlyContinue | Sort-Object { Get-Cost $_ })
if ($routes.Count -eq 0) { Write-Warning "no default route: is this PC online?"; exit 1 }
function Get-LanAddress($Route) { return (Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex $Route.InterfaceIndex | Select-Object -First 1).IPAddress }
$route = $routes[0]
$ip = Get-LanAddress $route

# ---- the router, asked directly (SSDP to find it, then SOAP)
# The internet part of the device described at $Url, or nothing. A router can answer as several devices (Wi-Fi setup too).
function Get-WanService([string]$Url, [string]$Gateway) {
    try { $x = [string](Invoke-WebRequest $Url -UseBasicParsing -TimeoutSec 5).Content } catch { return $null }
    $m = [regex]::Match($x, '(?s)<serviceType>(urn:schemas-upnp-org:service:WAN(?:IP|PPP)Connection:\d)</serviceType>.*?<controlURL>([^<]+)</controlURL>')
    if (-not $m.Success) { return $null }
    $c = New-Object uri ([uri]$Url), $m.Groups[2].Value
    if ($c.Host -ne $Gateway) { return $null }
    return @{ url = $c; type = $m.Groups[1].Value }
}
function Find-Router([string]$Lan, [string]$Gateway, [int]$Tries = 3) {
    foreach ($try in 1..$Tries) {
        $seen = @()
        $until = (Get-Date).AddSeconds(4)
        $u = New-Object Net.Sockets.UdpClient (New-Object Net.IPEndPoint ([Net.IPAddress]::Parse($Lan), 0))
        try {
            $u.Client.ReceiveTimeout = 2500
            foreach ($st in 'urn:schemas-upnp-org:device:InternetGatewayDevice:1', 'upnp:rootdevice') {
                $b = [Text.Encoding]::ASCII.GetBytes("M-SEARCH * HTTP/1.1`r`nHOST: 239.255.255.250:1900`r`nMAN: `"ssdp:discover`"`r`nMX: 2`r`nST: $st`r`n`r`n")
                [void]$u.Send($b, $b.Length, '239.255.255.250', 1900)
            }
            while ((Get-Date) -lt $until) {   # only the default gateway counts; a quiet network ends it sooner
                $ep = New-Object Net.IPEndPoint ([Net.IPAddress]::Any, 0)
                $r = [Text.Encoding]::ASCII.GetString($u.Receive([ref]$ep))
                if ("$($ep.Address)" -ne $Gateway -or $r -notmatch '(?im)^LOCATION:\s*(\S+)') { continue }
                $url = $Matches[1]
                if ($seen -contains $url -or ([uri]$url).Host -ne $Gateway) { continue }
                $seen += $url
                $found = Get-WanService $url $Gateway
                if ($found) { return $found }
            }
        } catch { } finally { $u.Close() }
    }
    return $null
}
# One request; returns the answer's XML. A refusal throws "router error <code>".
function Invoke-Router($R, [string]$Action, [string]$Fields) {
    $body = '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{0} xmlns:u="{1}">{2}</u:{0}></s:Body></s:Envelope>' -f $Action, $R.type, $Fields
    $more = @{}
    if ($PSVersionTable.PSVersion.Major -ge 6) { $more.SkipHeaderValidation = $true }   # it refuses the quoted charset, which UPnP asks for
    try {
        return [string](Invoke-WebRequest $R.url @more -Method Post -UseBasicParsing -TimeoutSec 6 -ContentType 'text/xml; charset="utf-8"' -Headers @{ SOAPAction = "`"$($R.type)#$Action`"" } -Body $body).Content
    } catch {
        $text = "$($_.ErrorDetails.Message)"   # PowerShell 7
        if ($text -notmatch 'errorCode') {
            try { $s = $_.Exception.Response.GetResponseStream(); if ($s.CanSeek) { $s.Position = 0 }; $text = (New-Object IO.StreamReader $s).ReadToEnd() } catch { }
        }
        if ($text -match '<errorCode>\s*(\d+)\s*<' -or $text -match 'UPnPError\s*(\d{3})') { throw "router error $($Matches[1])" }
        throw
    }
}
function Get-Tag([string]$Xml, [string]$Name) { return [regex]::Match($Xml, "<$Name[^>]*>([^<]*)</$Name>").Groups[1].Value }
function Get-Which($W) { return "<NewRemoteHost></NewRemoteHost><NewExternalPort>$($W.Port)</NewExternalPort><NewProtocol>$($W.Proto)</NewProtocol>" }

$maps = $null
$router = $null
if ($routes.Count -gt 1) {   # Windows' own object doesn't say which connection it means, so ask on each one
    :search foreach ($try in 1..3) {
        foreach ($r in $routes) {
            $router = Find-Router (Get-LanAddress $r) ([string]$r.NextHop) 1
            if ($router) { $route = $r; $ip = Get-LanAddress $r; break search }
        }
    }
}
if ($null -eq $router) { try { $maps = (New-Object -ComObject HNetCfg.NATUPnP).StaticPortMappingCollection } catch { } }
if ($null -eq $maps -and $null -eq $router) { $router = Find-Router $ip ([string]$route.NextHop) }
if ($null -eq $maps -and $null -eq $router) {
    Write-Warning "the router did not answer UPnP (turned off, or Windows network discovery is off). The other player may not reach the server; see COOP_GUIDE.md, Networking."
    exit 1
}

# The same four actions, whichever way the router is reached
function Get-Forward($W) {
    if ($router) {
        try { $x = Invoke-Router $router 'GetSpecificPortMappingEntry' (Get-Which $W) } catch { if ("$_" -match 'router error 714') { return $null }; throw }
        return [pscustomobject]@{ InternalClient = (Get-Tag $x 'NewInternalClient'); InternalPort = [int](Get-Tag $x 'NewInternalPort')
            Enabled = (Get-Tag $x 'NewEnabled') -match '^(1|true)$'; Description = (Get-Tag $x 'NewPortMappingDescription') }
    }
    try { return $maps.Item($W.Port, $W.Proto) } catch { return $null }
}
function Remove-Forward($W) {
    if ($router) { [void](Invoke-Router $router 'DeletePortMapping' (Get-Which $W)) } else { $maps.Remove($W.Port, $W.Proto) }
}
function Add-Forward($W) {
    if (-not $router) { [void]$maps.Add($W.Port, $W.Proto, $W.Port, $ip, $true, $W.Desc); return }
    $f = (Get-Which $W) + "<NewInternalPort>$($W.Port)</NewInternalPort><NewInternalClient>$ip</NewInternalClient><NewEnabled>1</NewEnabled><NewPortMappingDescription>$($W.Desc)</NewPortMappingDescription><NewLeaseDuration>0</NewLeaseDuration>"
    [void](Invoke-Router $router 'AddPortMapping' $f)
}
function Get-ExternalAddress {
    if ($router) { return Get-Tag (Invoke-Router $router 'GetExternalIPAddress' '') 'NewExternalIPAddress' }
    return [string]$maps.Item(10578, 'UDP').ExternalIPAddress
}

if ($Close) {
    $left = 0
    foreach ($w in $want) {
        try {
            $m = Get-Forward $w
            if ($m -and $m.InternalClient -eq $ip -and $m.Description -eq $w.Desc) { Remove-Forward $w; Write-Host ("  port forward {0} {1}: removed" -f $w.Proto, $w.Port) }
        } catch { Write-Warning ("could not remove port forward {0} {1}: {2}" -f $w.Proto, $w.Port, $_.Exception.Message); $left++ }
    }
    exit [int]($left -gt 0)
}

$bad = 0
foreach ($w in $want) {
    $m = $null
    try { $m = Get-Forward $w } catch { }
    $ok = $m -and $m.InternalClient -eq $ip -and $m.InternalPort -eq $w.Port -and $m.Enabled
    if ($ok) { Write-Host ("  port forward {0} {1} -> {2}: ok" -f $w.Proto, $w.Port, $ip); continue }
    $was = if ($m) { "points at $($m.InternalClient)" } else { "missing" }
    if ($Check) { Write-Warning ("port forward {0} {1} {2}" -f $w.Proto, $w.Port, $was); $bad++; continue }
    try {
        if ($m) { Remove-Forward $w }
        Add-Forward $w
        Write-Host ("  port forward {0} {1} -> {2}: re-added (was {3})" -f $w.Proto, $w.Port, $ip, $was)
    } catch {
        Write-Warning ("could not add port forward {0} {1}: {2}" -f $w.Proto, $w.Port, $_.Exception.Message); $bad++
    }
}
$rival = @($routes | Where-Object { $_.InterfaceIndex -ne $route.InterfaceIndex -and (Get-Cost $_) -le (Get-Cost $route) } | ForEach-Object { $_.InterfaceAlias })
if ($rival.Count) { Write-Host "  second connection: $($rival -join ', ')" }
if ($bad -eq 0) { try { Write-Host "  external address: $(Get-ExternalAddress)" } catch { } }
exit [int]($bad -gt 0)
