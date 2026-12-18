param([Parameter(Mandatory = $true)][string]$PhraseBase64)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$recognizerInfo = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
    Where-Object { $_.Culture.Name -eq "zh-TW" } |
    Select-Object -First 1
if ($null -eq $recognizerInfo) { throw "Traditional Chinese speech recognizer is unavailable" }
$recognizer = [System.Speech.Recognition.SpeechRecognitionEngine]::new($recognizerInfo)
$phrase = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($PhraseBase64))
$builder = [System.Speech.Recognition.GrammarBuilder]::new($phrase)
$builder.Culture = $recognizerInfo.Culture
$recognizer.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
$recognizer.SetInputToDefaultAudioDevice()
Register-ObjectEvent -InputObject $recognizer -EventName SpeechRecognized -Action {
    if ($Event.SourceEventArgs.Result.Confidence -ge 0.72) {
        [Console]::Out.WriteLine("__HEARD__")
        [Console]::Out.Flush()
    }
} | Out-Null
$recognizer.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
[Console]::Out.WriteLine("__READY__")
[Console]::Out.Flush()
try {
    while ($true) { Start-Sleep -Milliseconds 250 }
} finally {
    $recognizer.RecognizeAsyncCancel()
    $recognizer.Dispose()
}
