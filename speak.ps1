$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
$voice = $synth.GetInstalledVoices() |
    Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq "zh-TW" } |
    Select-Object -First 1
if ($null -eq $voice) { throw "Traditional Chinese voice is unavailable" }
$synth.SelectVoice($voice.VoiceInfo.Name)
[Console]::Out.WriteLine("__READY__")
[Console]::Out.Flush()
# Each input line is one UTF-8 sentence encoded as Base64.
while ($null -ne ($line = [Console]::In.ReadLine())) {
    $synth.Speak([System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line)))
    [Console]::Out.WriteLine("__DONE__")
    [Console]::Out.Flush()
}
