# Use the script's folder; fall back to the current folder if pasted into a console
$dir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }

Get-ChildItem -LiteralPath $dir -Filter *.mp4 -File | ForEach-Object {
    # Detect the codec of the first audio stream
    $codec = "$(& ffprobe -v error -select_streams a:0 -show_entries stream=codec_name -of default=nw=1:nk=1 $_.FullName)".Trim()

    if (-not $codec) {
        Write-Warning "No audio stream in $($_.Name), skipping."
        return
    }

    # Pick a container that can hold that codec as-is
    $ext = switch ($codec) {
        'aac'   { 'm4a' }
        'alac'  { 'm4a' }
        'mp3'   { 'mp3' }
        'ac3'   { 'ac3' }
        'eac3'  { 'eac3' }
        'opus'  { 'opus' }
        'flac'  { 'flac' }
        default { 'mka' }   # Matroska audio holds almost anything
    }

    $out = Join-Path $dir "$($_.BaseName).$ext"
    ffmpeg -hide_banner -n -i $_.FullName -map 0:a:0 -vn -c:a copy $out
}