<#
.SYNOPSIS
  Запуск CourtDraft AI (п.58).

.DESCRIPTION
  Поднимает backend на http://localhost:8000 и, при наличии фронтенда,
  dev-сервер на http://localhost:3000.

  В REAL-режиме (EMBEDDING_PROVIDER=local / LLM_PROVIDER=ollama / OLLAMA_ENABLED=true)
  скрипт автоматически поднимает Ollama и докачивает нужные модели.
  В MOCK-режиме Ollama не трогается. Флаг -SkipOllama отключает эту логику.
#>

param(
    [switch]$BackendOnly,
    [switch]$FrontendOnly,
    [switch]$SkipOllama
)

. (Join-Path $PSScriptRoot 'lib.ps1')

Write-Step 'CourtDraft AI — запуск'

$mode = Get-CurrentMode
Write-Info "Режим ИИ: LLM=$($mode.LLM) Embeddings=$($mode.Embedding)"

if (-not (Test-Path $script:VenvPython)) {
    Write-Err 'venv не найден. Сначала выполните: .\scripts\install.ps1'
    exit 1
}

# ── Ollama (REAL-режим) ────────────────────────────────────────────────────
if (-not $FrontendOnly -and -not $SkipOllama) {
    $envFile = Join-Path $script:ProjectRoot '.env'
    $llmProvider = Get-EnvFileValue -Path $envFile -Name 'LLM_PROVIDER' -Default 'mock'
    $embeddingProvider = Get-EnvFileValue -Path $envFile -Name 'EMBEDDING_PROVIDER' -Default 'mock'
    $ollamaEnabled = Get-EnvFileValue -Path $envFile -Name 'OLLAMA_ENABLED' -Default 'false'
    $ollamaNeeded = ($embeddingProvider -eq 'local') -or ($llmProvider -eq 'ollama') -or ($ollamaEnabled -eq 'true')

    if ($ollamaNeeded) {
        Write-Step 'Ollama (REAL-режим)'
        $ollamaBaseUrl = Get-EnvFileValue -Path $envFile -Name 'OLLAMA_BASE_URL' -Default 'http://127.0.0.1:11434'
        $ollamaBaseUrl = $ollamaBaseUrl.TrimEnd('/')
        $ollamaModel = Get-EnvFileValue -Path $envFile -Name 'OLLAMA_MODEL' -Default 'qwen3.5:4b'
        $embeddingModel = Get-EnvFileValue -Path $envFile -Name 'EMBEDDING_MODEL' -Default 'bge-m3'

        if (-not (Test-Command 'ollama')) {
            Write-Warn 'Ollama не установлена. Система продолжит в degraded-режиме (без локальной модели).'
            Write-Info 'Установите Ollama и повторите запуск, или используйте MOCK-режим в .env.'
        } else {
            $tags = Invoke-Json -Url "$ollamaBaseUrl/api/tags" -TimeoutSec 5
            if ($null -eq $tags) {
                Write-Info 'Ollama не отвечает, запускаю ollama serve...'
                try {
                    Start-Process -FilePath 'ollama' -ArgumentList 'serve' -WindowStyle Hidden | Out-Null
                } catch {
                    Write-Warn "Не удалось запустить ollama serve: $($_.Exception.Message)"
                }

                $ollamaReady = $false
                for ($waitIndex = 0; $waitIndex -lt 30; $waitIndex++) {
                    Start-Sleep -Seconds 1
                    $tags = Invoke-Json -Url "$ollamaBaseUrl/api/tags" -TimeoutSec 5
                    if ($null -ne $tags) {
                        $ollamaReady = $true
                        break
                    }
                }
                if (-not $ollamaReady) {
                    Write-Warn 'Ollama не поднялась за 30 секунд. Система продолжит в degraded-режиме.'
                    $tags = $null
                } else {
                    Write-Ok 'Ollama запущена.'
                }
            } else {
                Write-Ok 'Ollama уже доступна.'
            }

            if ($null -ne $tags) {
                $modelNames = @()
                try {
                    $modelsProp = $tags.PSObject.Properties['models']
                    if ($null -ne $modelsProp -and $null -ne $modelsProp.Value) {
                        $modelNames = @($modelsProp.Value | ForEach-Object { [string]$_.name })
                    }
                } catch {
                    $modelNames = @()
                }

                $requiredModels = @()
                if ($embeddingProvider -eq 'local') { $requiredModels += $embeddingModel }
                if ($llmProvider -eq 'ollama') { $requiredModels += $ollamaModel }
                $requiredModels = @($requiredModels | Select-Object -Unique)

                $missingModels = @()
                foreach ($wanted in $requiredModels) {
                    $found = $false
                    foreach ($name in $modelNames) {
                        if ($name -eq $wanted -or $name -like "${wanted}:*") {
                            $found = $true
                            break
                        }
                    }
                    if (-not $found) { $missingModels += $wanted }
                }

                $pulledOk = @()
                $pullFailed = @()
                foreach ($wanted in $missingModels) {
                    Write-Info "Загружаю модель $wanted, это может занять несколько минут..."
                    try {
                        & ollama pull $wanted
                        if ($LASTEXITCODE -eq 0) {
                            $pulledOk += $wanted
                        } else {
                            $pullFailed += $wanted
                            Write-Warn "Не удалось загрузить модель $wanted (код выхода: $LASTEXITCODE). Система продолжит в degraded-режиме."
                        }
                    } catch {
                        $pullFailed += $wanted
                        Write-Warn "Не удалось загрузить модель ${wanted}: $($_.Exception.Message). Система продолжит в degraded-режиме."
                    }
                }

                if ($pullFailed.Count -gt 0) {
                    Write-Warn 'Часть моделей не загружена. Эмбеддинги/LLM могут работать в degraded-режиме.'
                    Write-Info "Отсутствуют: $($pullFailed -join ', ')"
                }

                $readyModels = @()
                foreach ($wanted in $requiredModels) {
                    $isFailed = $false
                    foreach ($failed in $pullFailed) {
                        if ($failed -eq $wanted) { $isFailed = $true; break }
                    }
                    if (-not $isFailed) { $readyModels += $wanted }
                }
                if ($readyModels.Count -gt 0 -and $pullFailed.Count -eq 0) {
                    Write-Ok "Ollama готова. Модели: $($readyModels -join ', ')"
                } elseif ($readyModels.Count -gt 0) {
                    Write-Warn "Ollama частично готова. Доступны: $($readyModels -join ', '); отсутствуют: $($pullFailed -join ', ')"
                } else {
                    Write-Warn 'Ollama запущена, но нужные модели недоступны. Система продолжит в degraded-режиме.'
                }
            }
        }
    }
}

# ── Backend ────────────────────────────────────────────────────────────────
if (-not $FrontendOnly) {
    if (Test-PortInUse 8000) {
        Write-Info 'Backend уже слушает порт 8000, пропускаю.'
    } else {
        Write-Step 'Запуск backend'
        $logDir = Join-Path $script:BackendDir '.logs'
        New-Item -ItemType Directory -Path $logDir -Force | Out-Null

        $outLog = Join-Path $logDir 'backend.out.log'
        $errLog = Join-Path $logDir 'backend.err.log'

        Start-Process -FilePath $script:VenvPython `
            -ArgumentList '-m', 'uvicorn', 'app.main:app',
                         '--host', '127.0.0.1', '--port', '8000' `
            -WorkingDirectory $script:BackendDir `
            -RedirectStandardOutput $outLog `
            -RedirectStandardError $errLog `
            -WindowStyle Hidden

        # Ждём готовности вместо фиксированной паузы.
        $ready = $false
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Seconds 1
            if (Invoke-Json -Url 'http://127.0.0.1:8000/api/health' -TimeoutSec 3) {
                $ready = $true
                break
            }
        }

        if ($ready) {
            Write-Ok 'Backend       OK    http://localhost:8000'
            Write-Info 'API docs:     http://localhost:8000/docs'
        } else {
            Write-Err 'Backend не поднялся.'
            Write-Info "Лог: $errLog"
            Get-Content $errLog -Tail 20 -ErrorAction SilentlyContinue |
                ForEach-Object { Write-Info $_ }
            exit 1
        }
    }
}

# ── Frontend ───────────────────────────────────────────────────────────────
if (-not $BackendOnly) {
    $frontendDir = Join-Path $script:ProjectRoot 'frontend'
    if (Test-Path (Join-Path $frontendDir 'package.json')) {
        if (Test-PortInUse 3000) {
            Write-Info 'Frontend уже слушает порт 3000, пропускаю.'
        } else {
            Write-Step 'Запуск frontend'
            $logDir = Join-Path $script:ProjectRoot '.logs'
            New-Item -ItemType Directory -Path $logDir -Force | Out-Null

            Push-Location $frontendDir
            Start-Process -FilePath 'npm' -ArgumentList 'run', 'dev' `
                -WorkingDirectory $frontendDir `
                -RedirectStandardOutput (Join-Path $logDir 'frontend.out.log') `
                -RedirectStandardError (Join-Path $logDir 'frontend.err.log') `
                -WindowStyle Hidden
            Pop-Location

            Start-Sleep -Seconds 8
            if (Test-PortInUse 3000) {
                Write-Ok 'Frontend      OK    http://localhost:3000'
            } else {
                Write-Warn 'Frontend не поднялся, проверьте .logs\frontend.err.log'
            }
        }
    } else {
        Write-Info 'Frontend ещё не создан (Фаза 11), пропускаю.'
    }
}

# ── Итог ───────────────────────────────────────────────────────────────────
Write-Step 'Готово'
Write-Info 'Проверить:  .\scripts\health.ps1'
Write-Info 'Остановить: .\scripts\stop.ps1'
if ($mode.LLM -eq 'mock') {
    Write-Info ''
    Write-Info 'Режим MOCK: реальная модель не вызывается.'
    Write-Info 'Это штатно для машины 8 GB без GPU.'
}
