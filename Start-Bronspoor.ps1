#requires -Version 5.1
[CmdletBinding(DefaultParameterSetName = 'Start')]
param(
    [Parameter(ParameterSetName = 'Start')]
    [switch]$Heuristic,

    [Parameter(ParameterSetName = 'Start')]
    [switch]$WebSearch,

    [Parameter(Mandatory, ParameterSetName = 'Stop')]
    [switch]$Stop
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$frontend = Join-Path $root 'frontend'
$model = 'qwen3:4b-instruct'
$backendPort = 8000
$frontendPort = 5173
$ollamaPort = 11434
$searchPort = 18888
$backendUrl = "http://127.0.0.1:$backendPort"
$frontendUrl = "http://127.0.0.1:$frontendPort"
$ollamaUrl = "http://127.0.0.1:$ollamaPort"
$mode = if ($Heuristic) { 'heuristic' } else { 'ollama' }

# Separate state and logs per checkout. A mutex serializes access to the fixed ports.
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $checkout = [BitConverter]::ToString(
        $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($root.ToUpperInvariant()))
    ).Replace('-', '').Substring(0, 16)
} finally {
    $sha.Dispose()
}
$stateDir = Join-Path $env:LOCALAPPDATA "Bronspoor\startup\$checkout"
$mutex = [Threading.Mutex]::new($false, 'Local\Bronspoor-Startup')
$searchContainer = "bronspoor-searxng-$checkout".ToLowerInvariant()
$searchImage = 'docker.io/searxng/searxng@sha256:649ac027b32c7175cd21f7dfb52d2aac208a4366d8fdb5df9861320b8c377581'
$searchMarker = Join-Path $stateDir 'searxng.started'
$searchUrl = ([string]$env:SEARXNG_URL).Trim().TrimEnd('/')
$localSearch = $WebSearch -and -not $searchUrl
$searchStartedHere = $false
if ($localSearch) { $searchUrl = "http://127.0.0.1:$searchPort" }

function Get-ServiceProcess($Name) {
    $path = Join-Path $stateDir "$Name.json"
    if (-not (Test-Path -LiteralPath $path)) { return }
    $state = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
    $process = Get-Process -Id $state.pid -ErrorAction SilentlyContinue
    if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $state.started) {
        return $process
    }
    Remove-Item -LiteralPath $path
}

function Start-ServiceProcess($Name, $Executable, $Arguments, $Directory) {
    $process = Start-Process -FilePath $Executable -ArgumentList $Arguments -WorkingDirectory $Directory `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $stateDir "$Name.out.log") `
        -RedirectStandardError (Join-Path $stateDir "$Name.err.log")
    @{ pid = $process.Id; started = $process.StartTime.ToUniversalTime().Ticks.ToString(); mode = $mode; search_url = $searchUrl } |
        ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $stateDir "$Name.json") -Encoding ASCII
    return $process
}

function Get-Listener($Port) {
    Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
        Where-Object { $_.LocalAddress -in @('127.0.0.1', '0.0.0.0', '::') } |
        Select-Object -First 1
}

function Get-OwnedListener($Port, $Process) {
    $listener = Get-Listener $Port
    if ($listener) {
        $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
        # The Windows venv launcher can delegate to the base Python executable.
        if ($owner -and ($owner.ProcessId -eq $Process.Id -or $owner.ParentProcessId -eq $Process.Id)) {
            return Get-Process -Id $owner.ProcessId -ErrorAction SilentlyContinue
        }
    }
}

function Stop-ServiceProcess($Name, $Port) {
    $process = Get-ServiceProcess $Name
    if (-not $process) { return }
    $listener = Get-OwnedListener $Port $process
    Write-Host "Stop $Name (PID $($process.Id))..."
    # Attach a short-lived helper to the private console created by Start-Process.
    # Ctrl+C lets Uvicorn run lifespan shutdown; the current console stays attached.
    $signal = @'
import ctypes
import sys
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.FreeConsole()
if not (k.AttachConsole(int(sys.argv[1])) and
        k.SetConsoleCtrlHandler(None, True) and k.GenerateConsoleCtrlEvent(0, 0)):
    raise ctypes.WinError(ctypes.get_last_error())
'@
    & $python -c $signal $process.Id
    if ($LASTEXITCODE -ne 0 -and -not $process.HasExited) {
        throw "Windows kon $Name niet om een nette afsluiting vragen. Controleer PID $($process.Id) en probeer -Stop opnieuw."
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    while ((-not $process.HasExited) -or ($listener -and -not $listener.HasExited)) {
        if ([DateTime]::UtcNow -ge $deadline) {
            throw "$Name sluit nog af. Wacht tot het werk klaar is en probeer -Stop opnieuw."
        }
        Start-Sleep -Milliseconds 250
    }
    Remove-Item -LiteralPath (Join-Path $stateDir "$Name.json") -ErrorAction SilentlyContinue
}

function Invoke-LocalApi($Url, $Timeout = 2) {
    Invoke-RestMethod -Uri $Url -TimeoutSec $Timeout -MaximumRedirection 0
}

function Wait-Ready($Name, $Probe, $Process, $Timeout = 30) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Timeout)
    do {
        if ($Process -and $Process.HasExited) {
            throw "$Name is gestopt. Bekijk de logbestanden in $stateDir."
        }
        try {
            $result = & $Probe
            if ($result) { return $result }
        } catch {
            $lastError = $_.Exception.Message
        }
        Start-Sleep -Milliseconds 400
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "$Name is na $Timeout seconden niet gereed. Laatste API-fout: $lastError. Logs: $stateDir"
}

function Start-Ollama {
    $command = Get-Command ollama.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $command) {
        throw 'Ollama ontbreekt in PATH. Installeer Ollama, open PowerShell opnieuw en voer ollama pull qwen3:4b-instruct uit.'
    }
    $process = Get-ServiceProcess 'ollama'
    $tags = try { Invoke-LocalApi "$ollamaUrl/api/tags" } catch { $null }
    if (-not $tags -and -not $process -and -not (Get-Listener $ollamaPort)) {
        Write-Host 'Start Ollama...'
        $previousHost = $env:OLLAMA_HOST
        try {
            $env:OLLAMA_HOST = "127.0.0.1:$ollamaPort"
            $process = Start-ServiceProcess 'ollama' $command.Source 'serve' $root
            $startedHere.Add('ollama')
        } finally {
            $env:OLLAMA_HOST = $previousHost
        }
    }
    if (-not $tags -or $null -eq $tags.PSObject.Properties['models']) {
        Write-Host "Wacht op de lokale Ollama-API ($ollamaUrl)..."
        $tags = Wait-Ready 'Ollama' {
            $response = Invoke-LocalApi "$ollamaUrl/api/tags"
            if ($null -ne $response.PSObject.Properties['models']) { $response }
        } $process
    }
    if ($model -cnotin @($tags.models | ForEach-Object { $_.name })) {
        throw "Model $model ontbreekt. Open Ollama en voer 'ollama pull $model' uit. Start Bronspoor daarna opnieuw."
    }
    Write-Host "Warm $model op..."
    $body = @{
        model = $model; prompt = 'Zeg hallo.'; think = $false; stream = $false
        keep_alive = '30m'; options = @{ num_predict = 1 }
    } | ConvertTo-Json -Depth 3 -Compress
    try {
        $result = Invoke-RestMethod -Uri "$ollamaUrl/api/generate" -Method Post -ContentType 'application/json' `
            -Body $body -TimeoutSec 120 -MaximumRedirection 0
        $loaded = Invoke-LocalApi "$ollamaUrl/api/ps"
        if (-not $result.done -or $model -cnotin @($loaded.models | ForEach-Object { $_.name })) {
            throw 'Ollama bevestigt niet dat het model geladen is.'
        }
    } catch {
        throw "Opwarmen van $model mislukt. Controleer Ollama en beschikbaar geheugen. $($_.Exception.Message)"
    }
    Write-Host "$model is geladen in het geheugen."
}

function Get-SearchContainer {
    $item = & docker.exe container ls --all --filter "name=^/$searchContainer$" `
        --filter "label=org.bronspoor.checkout=$checkout" --format '{{.ID}}|{{.State}}'
    if ($LASTEXITCODE -ne 0) { throw 'De Docker-engine is niet bereikbaar.' }
    if ($item) {
        $id, $state = $item -split '\|', 2
        return @{ Id = $id; State = $state }
    }
}

function Start-LocalSearch {
    if (-not (Get-Command docker.exe -CommandType Application -ErrorAction SilentlyContinue)) {
        throw 'Docker ontbreekt. Installeer Docker Desktop of stel SEARXNG_URL in voor een bestaande SearXNG-server.'
    }
    $engine = & docker.exe info --format '{{.OSType}}' 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Start Docker Desktop...'
        & docker.exe desktop start --detach | Out-Host
        if ($LASTEXITCODE -ne 0) { throw 'Docker Desktop kon niet starten. Open Docker Desktop en controleer de foutmelding.' }
        $engine = Wait-Ready 'Docker-engine' {
            $type = & docker.exe info --format '{{.OSType}}' 2>$null
            if ($LASTEXITCODE -eq 0) { $type }
        } $null 60
    }
    if ($engine -ne 'linux') { throw 'Schakel Docker Desktop over naar Linux-containers voor SearXNG.' }
    $container = Get-SearchContainer
    if ($container -and $container.State -eq 'running') {
        Write-Host 'Gebruik de draaiende lokale SearXNG-container.'
        return
    }
    if (Get-Listener $searchPort) {
        throw "SearXNG-poort $searchPort is bezet. Stel SEARXNG_URL in om een bestaande instantie te gebruiken."
    }

    $config = Join-Path $stateDir 'searxng-settings.yml'
    if (-not (Test-Path -LiteralPath $config)) {
        $secret = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
        @"
use_default_settings:
  engines:
    keep_only:
      - duckduckgo
      - bing
      - crossref
search:
  default_lang: en
  formats:
    - html
    - json
server:
  secret_key: '$secret'
  limiter: false
engines:
  - name: bing
    disabled: false
  - name: crossref
    categories: [general, science]
    timeout: 5.0
    disabled: false
"@ | Set-Content -LiteralPath $config -Encoding ASCII
    }
    if (-not $container) {
        Write-Host 'Maak de lokale SearXNG-container aan. De eerste start kan de containerimage downloaden.'
        & docker.exe create --name $searchContainer --label "org.bronspoor.checkout=$checkout" `
            --publish "127.0.0.1:${searchPort}:8080" $searchImage | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'De SearXNG-container kon niet worden aangemaakt. Controleer Docker Desktop en internet.' }
        $container = Get-SearchContainer
    }
    & docker.exe cp $config "${searchContainer}:/etc/searxng/settings.yml"
    if ($LASTEXITCODE -ne 0) { throw 'De SearXNG-configuratie kon niet in de container worden geplaatst.' }
    & docker.exe start $container.Id | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "SearXNG kon niet starten. Bekijk docker logs $searchContainer." }
    $script:searchStartedHere = $true
    Set-Content -LiteralPath $searchMarker -Value $container.Id -Encoding ASCII
}

function Stop-LocalSearch {
    if (-not (Test-Path -LiteralPath $searchMarker)) { return }
    $container = Get-SearchContainer
    if ($container -and $container.Id -eq (Get-Content -LiteralPath $searchMarker) -and $container.State -eq 'running') {
        Write-Host 'Stop de door deze starter beheerde SearXNG-container...'
        & docker.exe stop $container.Id | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "SearXNG kon niet stoppen. Bekijk docker logs $searchContainer." }
    }
    Remove-Item -LiteralPath $searchMarker
}

function Test-WebSearch {
    $parsed = $null
    if (-not [uri]::TryCreate($searchUrl, [UriKind]::Absolute, [ref]$parsed) -or
        ($parsed.Scheme -ne 'https' -and ($parsed.Scheme -ne 'http' -or -not $parsed.IsLoopback)) -or
        $parsed.UserInfo -or $parsed.Query -or $parsed.Fragment) {
        throw 'SEARXNG_URL moet een HTTPS-basisadres of een lokaal HTTP-basisadres zijn, zonder credentials, query of fragment.'
    }
    Write-Host 'Controleer of SearXNG bruikbare zoekresultaten teruggeeft...'
    $null = Wait-Ready 'SearXNG-zoekopdracht' {
        $response = Invoke-RestMethod -Uri "$searchUrl/search" -Method Post -MaximumRedirection 0 -TimeoutSec 9 `
            -Body @{ q = 'water boiling point'; format = 'json'; categories = 'general' }
        if (@($response.results | Where-Object { $_.title -and $_.url -match '^https?://[^/]' }).Count -gt 0) { $true }
    } $null 30
    Write-Host 'SearXNG is gereed.'
}

$ports = @{ backend = $backendPort; frontend = $frontendPort; ollama = $ollamaPort }
$startedHere = [Collections.Generic.List[string]]::new()
$locked = $false
try {
    try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw 'Er loopt al een start- of stopactie. Wacht tot die klaar is.' }
    if ($Stop) {
        $backendProcess = Get-ServiceProcess 'backend'
        if ($backendProcess -and (Get-OwnedListener $backendPort $backendProcess)) {
            if ((Invoke-LocalApi "$backendUrl/api/health").research_active) {
                throw 'Er loopt nog een brononderzoek. Laat het afronden en probeer -Stop opnieuw.'
            }
            $recordings = Invoke-LocalApi "$backendUrl/api/recordings" 10
            foreach ($recording in $recordings) {
                if ($recording.status -in @('queued', 'transcribing') -or
                    ($recording.status -eq 'ready' -and
                    (Invoke-LocalApi "$backendUrl/api/recordings/$($recording.id)" 10).analysis_status -in @('queued', 'running'))) {
                    throw 'Er loopt nog een transcriptie of analyse. Laat die afronden en probeer -Stop opnieuw.'
                }
            }
        }
        foreach ($name in @('frontend', 'backend', 'ollama')) {
            Stop-ServiceProcess $name $ports[$name]
        }
        Stop-LocalSearch
        Write-Host 'De door deze starter beheerde processen zijn afgesloten.'
        return
    }

    $null = New-Item -ItemType Directory -Force -Path $stateDir
    $backendProcess = Get-ServiceProcess 'backend'
    $frontendProcess = Get-ServiceProcess 'frontend'
    foreach ($name in @('backend', 'frontend')) {
        $listener = Get-Listener $ports[$name]
        $owned = if ($name -eq 'backend') { $backendProcess } else { $frontendProcess }
        if ($listener -and (-not $owned -or -not (Get-OwnedListener $ports[$name] $owned))) {
            throw "Poort $($ports[$name]) is bezet (PID $($listener.OwningProcess)). Sluit die server in de oorspronkelijke terminal en probeer opnieuw."
        }
    }
    if ($backendProcess) {
        $state = Get-Content -LiteralPath (Join-Path $stateDir 'backend.json') -Raw | ConvertFrom-Json
        if ($state.mode -ne $mode -or [string]$state.search_url -cne $searchUrl) {
            throw 'De backend draait in een andere modus. Voer eerst .\Start-Bronspoor.ps1 -Stop uit.'
        }
    }
    $node = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $vite = Join-Path $frontend 'node_modules\vite\bin\vite.js'
    if (-not (Test-Path -LiteralPath $python)) { throw 'Python-omgeving ontbreekt. Volg Installatie op Windows in README.md.' }
    if (-not $node -or -not (Test-Path -LiteralPath $vite)) { throw 'Node.js of Vite ontbreekt. Volg Installatie op Windows in README.md.' }

    if ($localSearch) { Start-LocalSearch }
    if ($searchUrl) { Test-WebSearch }

    if ($Heuristic) {
        Write-Host 'Startmodus: herkenningsregels. Nederlands voor nieuwe transcripties.'
        $backendModel = ''
    } else {
        Write-Host 'Startmodus: Ollama. Nederlands voor nieuwe transcripties.'
        Start-Ollama
        $backendModel = $model
    }
    if (-not $backendProcess) {
        Write-Host "Start FastAPI op $backendUrl..."
        # Set the child environment in Python: PowerShell 5.1 removes empty env values.
        $launch = "import os,runpy; os.environ.update(WHISPER_LANGUAGE='nl',OLLAMA_URL='$ollamaUrl',OLLAMA_MODEL='$backendModel'); runpy.run_module('uvicorn',run_name='__main__')"
        $previousSearchUrl = $env:SEARXNG_URL
        try {
            $env:SEARXNG_URL = $searchUrl
            $backendProcess = Start-ServiceProcess 'backend' $python "-u -c `"$launch`" app.main:app --app-dir backend --host 127.0.0.1 --port $backendPort --timeout-graceful-shutdown 10" $root
        } finally {
            $env:SEARXNG_URL = $previousSearchUrl
        }
        $startedHere.Add('backend')
    } else { Write-Host 'Gebruik de draaiende FastAPI-backend van deze starter.' }
    $null = Wait-Ready 'FastAPI' {
        $health = Invoke-LocalApi "$backendUrl/api/health"
        if ($health.status -eq 'ok' -and $health.suggestion_provider -eq $mode -and
            [bool]$health.web_search_enabled -eq [bool]$searchUrl -and
            [string]$health.ollama_model -ceq $backendModel -and (Get-OwnedListener $backendPort $backendProcess)) { $health }
    } $backendProcess

    if (-not $frontendProcess) {
        Write-Host "Start Vite op $frontendUrl..."
        $frontendProcess = Start-ServiceProcess 'frontend' $node.Source "`"$vite`" --host 127.0.0.1" $frontend
        $startedHere.Add('frontend')
    } else { Write-Host 'Gebruik de draaiende Vite-server van deze starter.' }
    $null = Wait-Ready 'Vite en de API-proxy' {
        $page = Invoke-WebRequest -Uri $frontendUrl -TimeoutSec 2 -UseBasicParsing -MaximumRedirection 0
        $health = Invoke-LocalApi "$frontendUrl/api/health"
        if ($page.Content -match '<title>Bronspoor' -and $health.status -eq 'ok' -and
            [bool]$health.web_search_enabled -eq [bool]$searchUrl -and
            $health.suggestion_provider -eq $mode -and [string]$health.ollama_model -ceq $backendModel -and
            (Get-OwnedListener $frontendPort $frontendProcess)) { $true }
    } $frontendProcess
    Write-Host "Bronspoor is gereed: $frontendUrl. Logs: $stateDir"
    try { Start-Process "$frontendUrl/" } catch {
        Write-Warning "Open $frontendUrl handmatig. Windows kon de standaardbrowser niet starten."
    }
} catch {
    $message = $_.Exception.Message
    for ($index = $startedHere.Count - 1; $index -ge 0; $index--) {
        $name = $startedHere[$index]
        try { Stop-ServiceProcess $name $ports[$name] } catch { Write-Warning $_.Exception.Message }
    }
    if ($searchStartedHere) {
        try { Stop-LocalSearch } catch { Write-Warning $_.Exception.Message }
    }
    Write-Error $message -ErrorAction Continue
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
