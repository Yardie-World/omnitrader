# ---------------------------------------------------------------------------
# OmniTrader AI - credential setup helper (Windows PowerShell)
#
# Writes only the keys you supply into backend\.env, preserving every other
# line, and leaves the paper-only safety locks untouched. Run from anywhere:
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup_api_keys.ps1 -Prompt
#
# or pass just the ones you have:
#
#   .\scripts\setup_api_keys.ps1 -PolygonKey "..." -FinnhubKey "..."
#   .\scripts\setup_api_keys.ps1 -TwelveDataKey "..."
#
# The same keys can be managed from the UI: Settings -> Data & Brokers
# (masked fields + read-only connection tests).
# ---------------------------------------------------------------------------
[CmdletBinding()]
param(
    [string]$PolygonKey,
    [string]$TwelveDataKey,
    [string]$TiingoToken,
    [string]$AlphaVantageKey,
    [string]$FinnhubKey,
    [string]$OpenAIKey,
    [string]$AnthropicKey,
    [string]$DeepSeekKey,
    [string]$GroqKey,
    [string]$TokenHarborKey,
    [string]$AlpacaKey,
    [string]$AlpacaSecret,
    [string]$BinanceKey,
    [string]$BinanceSecret,
    [string]$OandaToken,
    [string]$OandaAccount,
    [string]$TelegramBotToken,
    [string]$TelegramChatId,
    [switch]$Prompt
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$envPath = Join-Path $repo 'backend\.env'
if (-not (Test-Path -LiteralPath $envPath)) {
    $template = Join-Path $repo '.env.example'
    if (Test-Path -LiteralPath $template) {
        Copy-Item -LiteralPath $template -Destination $envPath
        Write-Host "Created backend\.env from .env.example" -ForegroundColor Yellow
    } else {
        New-Item -ItemType File -Path $envPath | Out-Null
        Write-Host "Created empty backend\.env" -ForegroundColor Yellow
    }
}

function Read-SecretValue([string]$Label) {
    $secure = Read-Host -Prompt $Label -AsSecureString
    if ($null -eq $secure -or $secure.Length -eq 0) { return '' }
    return [System.Net.NetworkCredential]::new('', $secure).Password.Trim()
}

$supplied = @{}
$plain = [ordered]@{
    POLYGON_API_KEY    = $PolygonKey
    TWELVEDATA_API_KEY = $TwelveDataKey
    TIINGO_TOKEN       = $TiingoToken
    ALPHAVANTAGE_KEY   = $AlphaVantageKey
    FINNHUB_API_KEY    = $FinnhubKey
    OPENAI_API_KEY     = $OpenAIKey
    ANTHROPIC_API_KEY  = $AnthropicKey
    DEEPSEEK_API_KEY   = $DeepSeekKey
    GROQ_API_KEY       = $GroqKey
    TOKEN_HARBOR_API_KEY = $TokenHarborKey
    ALPACA_API_KEY     = $AlpacaKey
    ALPACA_SECRET      = $AlpacaSecret
    BINANCE_API_KEY    = $BinanceKey
    BINANCE_SECRET     = $BinanceSecret
    OANDA_API_TOKEN    = $OandaToken
    OANDA_ACCOUNT_ID   = $OandaAccount
    TELEGRAM_BOT_TOKEN = $TelegramBotToken
    TELEGRAM_CHAT_ID   = $TelegramChatId
}
foreach ($entry in $plain.GetEnumerator()) {
    if (-not [string]::IsNullOrWhiteSpace($entry.Value)) { $supplied[$entry.Key] = $entry.Value.Trim() }
}

if ($Prompt) {
    Write-Host ''
    Write-Host 'Press Enter to skip a key. Input is hidden for secrets.' -ForegroundColor Cyan
    $prompts = [ordered]@{
        POLYGON_API_KEY    = 'Massive (Polygon.io) API key'
        TWELVEDATA_API_KEY = 'Twelve Data API key'
        TIINGO_TOKEN       = 'Tiingo token'
        ALPHAVANTAGE_KEY   = 'Alpha Vantage key'
        FINNHUB_API_KEY    = 'Finnhub key'
        OPENAI_API_KEY     = 'OpenAI API key'
        ANTHROPIC_API_KEY  = 'Anthropic API key'
        DEEPSEEK_API_KEY   = 'DeepSeek API key'
        GROQ_API_KEY       = 'Groq API key'
        TOKEN_HARBOR_API_KEY = 'Token Harbor Universal Key'
        ALPACA_API_KEY     = 'Alpaca API key ID'
        ALPACA_SECRET      = 'Alpaca secret key'
        BINANCE_API_KEY    = 'Binance API key'
        BINANCE_SECRET     = 'Binance secret key'
        OANDA_API_TOKEN    = 'OANDA API token'
        TELEGRAM_BOT_TOKEN = 'Telegram bot token'
    }
    foreach ($entry in $prompts.GetEnumerator()) {
        if ($supplied.ContainsKey($entry.Key)) { continue }
        $value = Read-SecretValue $entry.Value
        if (-not [string]::IsNullOrWhiteSpace($value)) { $supplied[$entry.Key] = $value }
    }
    foreach ($entry in ([ordered]@{ OANDA_ACCOUNT_ID = 'OANDA account ID (visible)'; TELEGRAM_CHAT_ID = 'Telegram chat ID (visible)' }).GetEnumerator()) {
        if ($supplied.ContainsKey($entry.Key)) { continue }
        $value = (Read-Host -Prompt $entry.Value).Trim()
        if (-not [string]::IsNullOrWhiteSpace($value)) { $supplied[$entry.Key] = $value }
    }
}

if ($supplied.Count -eq 0) {
    Write-Host ''
    Write-Host 'No keys supplied. Nothing changed.' -ForegroundColor Yellow
    Write-Host 'Use -Prompt for interactive entry, or pass -PolygonKey/-OpenAIKey/... explicitly.' -ForegroundColor Yellow
    Write-Host 'Examples of where to get keys: docs\INTEGRATIONS.md and Settings -> Data & Brokers.' -ForegroundColor Yellow
    exit 0
}

# Reject newlines/control characters so a key cannot inject extra env lines.
foreach ($key in $supplied.Keys) {
    if ($supplied[$key] -match '[\x00-\x1f\x7f]') {
        throw "Value for $key contains control characters; refusing to write."
    }
    if ($supplied[$key].Length -gt 2048) {
        throw "Value for $key is too long; refusing to write."
    }
}

$backup = "$envPath.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
Copy-Item -LiteralPath $envPath -Destination $backup
$lines = [System.Collections.Generic.List[string]]::new()
foreach ($line in [System.IO.File]::ReadAllLines($envPath)) { $lines.Add($line) }

$updated = @()
foreach ($key in $supplied.Keys) {
    $value = $supplied[$key]
    $pattern = '^\s*' + [regex]::Escape($key) + '\s*='
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match $pattern) {
            $lines[$i] = "$key=$value"
            $found = $true
            break
        }
    }
    if (-not $found) {
        $lines.Add("$key=$value")
    }
    $updated += $key
}

[System.IO.File]::WriteAllLines($envPath, $lines, [System.Text.UTF8Encoding]::new($false))
Remove-Item -LiteralPath $backup -Force
Write-Host ''
Write-Host ("Updated {0} key(s) in backend\.env: {1}" -f $updated.Count, ($updated -join ', ')) -ForegroundColor Green
Write-Host 'The running API hot-reloads env credentials when saved from Settings; otherwise restart it.' -ForegroundColor Cyan
Write-Host 'Paper-only safety locks were NOT changed.' -ForegroundColor Cyan
