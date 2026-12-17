# Installe l'Atelier sur PC-NVIDIA (à lancer sur PC-NVIDIA, en administrateur, depuis kit-atelier).
# 1. Tâche planifiée « Basalte_Atelier » : pythonw atelier.py à l'ouverture de session de AI (comme Basalte_Cluster).
# 2. Règle de pare-feu : port 11600 ouvert au réseau local seulement.
$ErrorActionPreference = "Stop"
$dossier = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = "C:\Users\AI\AppData\Local\Python\pythoncore-3.15-64\pythonw.exe"
$modele = Get-ScheduledTask -TaskName Basalte_Cluster
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$dossier\atelier.py`"" -WorkingDirectory $dossier
$reglages = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName Basalte_Atelier -Action $action -Trigger $modele.Triggers -Principal $modele.Principal `
    -Settings $reglages -Description "Atelier Basalte : poste de travail multi-agents (port 11600, réseau local)" -Force | Out-Null
if (-not (Get-NetFirewallRule -DisplayName "Basalte - Atelier (reseau local)" -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName "Basalte - Atelier (reseau local)" -Direction Inbound -Protocol TCP -LocalPort 11600 `
        -RemoteAddress LocalSubnet -Action Allow -Profile Any | Out-Null
}
"Installé. Démarrage : schtasks /Run /TN Basalte_Atelier"
