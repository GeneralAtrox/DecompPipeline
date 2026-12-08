# Checks or installs the AWS command line on a Windows machine. Opt-in: only a machine that fetches discs from an S3 bucket needs it.
# Modes: check | install. Output lines: TOOL ok aws-cli <version> | TOOL missing aws-cli | INSTALL <what happened>. ASCII only (it travels over ssh stdin).
# The MSI comes from awscli.amazonaws.com over https and runs only when its Authenticode signature is valid and names Amazon Web Services.
# Nearest existing: machine_setup.ps1 (Get-Verified, Invoke-Installer) - it is at its 400-line limit and checks a SHA-256 per download; AWS publishes none for its latest MSI, so the signature is checked.
param([string]$Mode = 'check')
$ErrorActionPreference = 'Stop'
$exe = "$env:ProgramFiles\Amazon\AWSCLIV2\aws.exe"
function Find-Aws { $c = Get-Command aws.exe -ErrorAction SilentlyContinue; if ($c) { return $c.Source }; if (Test-Path $exe) { return $exe }; return $null }
function Show-Aws { $a = Find-Aws; if ($a) { 'TOOL ok aws-cli ' + ((& $a --version 2>&1 | Out-String).Trim()) } else { 'TOOL missing aws-cli' } }
if ($Mode -eq 'install' -and -not (Find-Aws)) {
  try {
    $d = "$env:SystemDrive\Projects\DecompPipeline\.work\setup"
    New-Item -ItemType Directory -Force -Path $d | Out-Null
    $f = "$d\AWSCLIV2.msi"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -UseBasicParsing -Uri 'https://awscli.amazonaws.com/AWSCLIV2.msi' -OutFile $f
    $s = Get-AuthenticodeSignature -FilePath $f
    if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Amazon Web Services') { Remove-Item $f -Force; throw "signature $($s.Status) $($s.SignerCertificate.Subject)" }
    $p = Start-Process -FilePath msiexec.exe -ArgumentList '/i', $f, '/qn', '/norestart' -Wait -PassThru
    Remove-Item $f -Force
    if (@(0, 3010) -notcontains $p.ExitCode) { throw "msiexec exit $($p.ExitCode)" }
    'INSTALL aws-cli installed'
  } catch { 'INSTALL FAILED ' + $_.Exception.Message }
}
Show-Aws
