param([string]$DestinationDirectory, [string]$BuildDirectory, [string]$ToolsDirectory, [string]$PythonExecutable, [string]$ExecutableName='TamanKeet-Scouting-Autonomo-v3')
$ErrorActionPreference='Stop'
$repoPath=$PSScriptRoot
$outputPath=if($DestinationDirectory){$DestinationDirectory}else{Join-Path $repoPath 'dist-exe'}
$buildPath=if($BuildDirectory){$BuildDirectory}else{Join-Path $repoPath 'build-exe'}
$toolPath=if($ToolsDirectory){$ToolsDirectory}else{Join-Path $buildPath 'tools'}
$null=New-Item -ItemType Directory -Force -Path $outputPath,$buildPath,$toolPath
foreach($toolName in @('ffmpeg','ffprobe','node')) {
 $sourcePath=(Get-Command $toolName -ErrorAction Stop).Source
 Copy-Item -LiteralPath $sourcePath -Destination (Join-Path $toolPath ($toolName+'.exe')) -Force
}
$buildArgs=@('-m','PyInstaller','--noconfirm','--onefile','--name',$ExecutableName,'--distpath',$outputPath,'--workpath',$buildPath,'--specpath',$buildPath,'--paths',$repoPath)
foreach($module in @('backend','capture','integrations')){$buildArgs+=@('--collect-submodules',$module)}
foreach($module in @('rapidocr_onnxruntime','playwright','yt_dlp','yt_dlp_ejs','resvg_py')){$buildArgs+=@('--collect-all',$module)}
$buildArgs+=@('--collect-binaries','onnxruntime','--collect-data','onnxruntime')
$buildArgs+=@('--add-data',((Join-Path $repoPath 'frontend')+';frontend'),'--add-data',((Join-Path $repoPath 'Scouts\dist')+';Scouts/dist'),'--add-binary',((Join-Path $toolPath '*')+';tools'),(Join-Path $repoPath 'desktop\automatic_launcher.py'))
$pythonPath=if($PythonExecutable){$PythonExecutable}else{Join-Path $repoPath '.venv\Scripts\python.exe'}
& $pythonPath @buildArgs
exit $LASTEXITCODE
