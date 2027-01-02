# College notes reader for Windows: downloads the program and its fonts for this user only (no administrator), checks them, adds a Start menu entry.
# Run again to update or repair. Remove: delete the folder "College notes" in %LOCALAPPDATA% and the Start menu entry.
& {
  $ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
  $site = if ($env:NR_SITE) { $env:NR_SITE } else { '@SITE@' }
  if (-not [Environment]::Is64BitOperatingSystem) { Write-Host 'This version is for 64-bit Windows 10 or 11.'; return }
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $dir = Join-Path $env:LOCALAPPDATA 'College notes'; $tmp = Join-Path $env:TEMP ('notes-' + [guid]::NewGuid()); New-Item -ItemType Directory $tmp, "$dir\fonts" -Force | Out-Null
  try {
    Invoke-WebRequest -UseBasicParsing "$site/reader/app.txt" -OutFile "$tmp\list"
    $rows = Get-Content "$tmp\list" | ForEach-Object { , ($_ -split "`t") }
    foreach ($w in @(@('windows-x86_64', 'nreader.exe'), @('fonts', 'fonts.tar.gz'))) {
      $r = $rows | Where-Object { $_[0] -eq $w[0] } | Select-Object -Last 1
      if (-not $r) { Write-Host 'There is no version for this computer yet.'; return }
      $url = if ($r[5].StartsWith('/')) { $site + $r[5] } else { $r[5] }
      Write-Host ('Downloading {0} ({1:n1} MB)' -f $w[1], ([long]$r[2] / 1MB))
      Invoke-WebRequest -UseBasicParsing $url -OutFile "$tmp\$($w[1])"
      if ((Get-FileHash "$tmp\$($w[1])" -Algorithm SHA256).Hash -ne $r[3]) { Write-Host 'The download was damaged. Nothing was installed.'; return }
    }
    & "$env:SystemRoot\System32\tar.exe" -xzf "$tmp\fonts.tar.gz" -C "$dir\fonts"
    Remove-Item "$dir\nreader.exe.old" -Force -ErrorAction SilentlyContinue
    if (Test-Path "$dir\nreader.exe") { Move-Item "$dir\nreader.exe" "$dir\nreader.exe.old" -Force }      # works while it is running
    Move-Item "$tmp\nreader.exe" "$dir\nreader.exe"; Copy-Item "$dir\fonts\icon.ico" "$dir\icon.ico" -Force
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'College notes.lnk'))
    $s.TargetPath = "$dir\nreader.exe"; $s.WorkingDirectory = $dir; $s.IconLocation = "$dir\icon.ico"; $s.Save()
    Write-Host 'Installed. Open "College notes" from the Start menu.'
  } finally { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
}
