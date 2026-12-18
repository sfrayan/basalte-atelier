# Basalte Lab : installe l'application sur ce PC (menu Démarrer + bureau).
# Elle s'ouvre dans sa propre fenêtre Edge, sans barre d'adresse, avec son icône.
# Le micro (dictée) n'est permis par Edge que sur une adresse « sûre » : on déclare l'Atelier du réseau local
# comme sûr pour ce profil Edge dédié uniquement (le profil normal d'Edge n'est pas touché).
param([string]$Adresse = "http://192.168.1.10:11600")
$ErrorActionPreference = "Stop"
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $edge) { throw "Microsoft Edge est introuvable." }
$dossier = Join-Path $env:LOCALAPPDATA "BasalteLab"
New-Item -ItemType Directory -Force $dossier | Out-Null
$icone = Join-Path $dossier "basalte.ico"
Invoke-WebRequest -UseBasicParsing "$Adresse/statique/basalte.ico" -OutFile $icone
$args_ = "--app=$Adresse/ --user-data-dir=`"$dossier\edge`" --unsafely-treat-insecure-origin-as-secure=$Adresse --no-first-run"
$ws = New-Object -ComObject WScript.Shell
$liens = @((Join-Path ([Environment]::GetFolderPath("Programs")) "Basalte Lab.lnk"), (Join-Path ([Environment]::GetFolderPath("Desktop")) "Basalte Lab.lnk"))
foreach ($lnk in $liens) {
  $r = $ws.CreateShortcut($lnk); $r.TargetPath = $edge; $r.Arguments = $args_; $r.IconLocation = $icone
  $r.Description = "Basalte Lab : les agents de la Ruche"; $r.Save(); "Raccourci : $lnk"
}
"Installé. Lance « Basalte Lab » depuis le menu Démarrer ou le bureau."
