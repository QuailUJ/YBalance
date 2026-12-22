"""檢查這台電腦能不能跑 Y balance test，每一項都附處理方法。"""
import platform
import re
import subprocess
from importlib import metadata

from camera import prepare_zed_sdk, sdk_root

OK, WARN, FAIL = "正常", "注意", "有問題"
SDK_PAGE = "https://www.stereolabs.com/developers/release"
LANGUAGE_PATH = "設定 → 時間與語言 → 語言與地區 → 中文（台灣）→ 語言選項"

_SYSTEM_QUERY = (
    "$ErrorActionPreference='SilentlyContinue';"
    "Add-Type -AssemblyName System.Speech;"
    "$gpu=(Get-CimInstance Win32_VideoController | ForEach-Object Name) -join '|';"
    "$voice=[bool]((New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices()"
    " | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'zh-TW' });"
    "$rec=[bool]([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()"
    " | Where-Object { $_.Culture.Name -eq 'zh-TW' });"
    "\"$gpu`n$voice`n$rec\""
)


def _item(name, state, detail, fix=""):
    return {"name": name, "state": state, "detail": detail, "fix": fix if state != OK else ""}


def _system():
    """回傳（顯示卡名稱清單, 有繁中語音, 有繁中辨識器）；查不到時為 None。"""
    try:
        output = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", _SYSTEM_QUERY],
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip().splitlines()
        return [g for g in output[0].split("|") if g], output[1] == "True", output[2] == "True"
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def required_sdk():
    """程式內建的 ZED Python 元件版本（例如 5.4），電腦裝的 SDK 要同一版。"""
    try:
        return ".".join(metadata.version("pyzed").split(".")[:2])
    except metadata.PackageNotFoundError:
        return None


def installed_sdk():
    try:
        text = (sdk_root() / "zed-config-version.cmake").read_text(encoding="utf-8", errors="ignore")
        return re.search(r'PACKAGE_VERSION "([\d.]+)"', text).group(1)
    except (OSError, AttributeError):
        return None


def _check_gpu(system):
    name = "NVIDIA 顯示卡"
    if system is None:
        return _item(name, WARN, "無法查詢顯示卡。", "請確認這台電腦有 NVIDIA 顯示卡。")
    nvidia = [g for g in system[0] if "nvidia" in g.lower()]
    if nvidia:
        return _item(name, OK, nvidia[0])
    return _item(name, FAIL, f"偵測到的顯示卡：{'、'.join(system[0]) or '無'}",
                 "ZED 的人體追蹤一定要 NVIDIA 顯示卡，請換一台有 NVIDIA 顯示卡的電腦。")


def _check_sdk():
    name = "ZED SDK"
    need, have = required_sdk(), installed_sdk()
    wanted = f"ZED SDK {need}" if need else "ZED SDK"
    install = f"到 {SDK_PAGE} 下載 {wanted}（Windows 版）並安裝，安裝時同意一併安裝 CUDA，裝完重新開機。"
    try:
        prepare_zed_sdk()
    except RuntimeError as exc:
        return _item(name, FAIL, str(exc), install)
    if have is None:
        return _item(name, WARN, f"已安裝在 {sdk_root()}，但讀不到版本。", f"這個程式需要 {wanted}。")
    if need and ".".join(have.split(".")[:2]) != need:
        return _item(name, FAIL, f"電腦裝的是 {have}，這個程式需要 {need}。", f"先移除現有的 ZED SDK，再{install}")
    return _item(name, OK, f"版本 {have}")


def _check_camera(camera_in_use, camera_error=""):
    """回傳（ZED 元件, 相機）兩項。camera_error 是本程式剛才開相機時 SDK 回的訊息。"""
    reported = f"開啟時的錯誤訊息：{camera_error}　" if camera_error else ""
    try:
        prepare_zed_sdk()
        import pyzed.sl as sl
        devices = sl.Camera.get_device_list()
    except Exception as exc:
        return [
            _item("ZED 元件載入", FAIL, f"{type(exc).__name__}: {exc}",
                  "更新 NVIDIA 顯示卡驅動程式，並重新安裝 ZED SDK（安裝時同意一併安裝 CUDA），裝完重新開機。"),
            _item("ZED MINI 相機", WARN, "ZED 元件無法載入，所以無法檢查相機。", "先處理上一項。"),
        ]
    loaded = _item("ZED 元件載入", OK, f"SDK {sl.Camera.get_sdk_version()}")
    name = "ZED MINI 相機"
    if camera_in_use:
        return [loaded, _item(name, OK, "本程式使用中")]
    if not devices:
        return [loaded, _item(name, FAIL, f"{reported}沒有偵測到相機。",
                              "把 ZED MINI 直接接在電腦的 USB 3.0 插孔（通常是藍色），不要經過集線器；"
                              "還是不行就換一個插孔或換一條線。")]
    device = devices[0]
    serial = f"序號 {device.serial_number}" if device.serial_number else "讀不到序號"
    label = f"{device.camera_model}（{serial}）"
    if device.camera_state != sl.CAMERA_STATE.AVAILABLE:
        # SDK 只回報「不可用」，分不出是被佔用還是連接有問題，兩種處理方法都要給。
        return [loaded, _item(name, FAIL, f"{reported}{label} 有接上，但目前無法開啟：可能被其他程式佔用，或 USB 連接不穩。",
                              "1. 關掉 ZED Explorer、ZED Depth Viewer；在工作管理員結束多餘的 pythonw.exe 或 YBalance.exe。"
                              "2. 拔掉相機，改插電腦本身的 USB 3.0 插孔（不要經過集線器），等 10 秒再按「重新連接相機」。"
                              "3. 還是不行就重新開機；再不行請開 ZED Explorer，那裡也沒有畫面就是相機、線或插孔的問題。")]
    if camera_error:
        return [loaded, _item(name, FAIL, f"{reported}{label} 現在偵測得到，但剛才開啟失敗。",
                              "按「重新連接相機」再試一次；還是失敗請按「複製結果」回報。")]
    return [loaded, _item(name, OK, label)]


def _check_speech(system):
    if system is None:
        return [_item("指導語語音", WARN, "無法查詢語音。", "沒有語音時指導語會顯示在畫面上，仍可測驗。")]
    voice = _item("指導語語音", OK, "繁體中文語音可用") if system[1] else _item(
        "指導語語音", WARN, "沒有繁體中文語音，指導語只會顯示在畫面上。",
        f"{LANGUAGE_PATH}，安裝「文字轉語音」後重新開機。不安裝也可以測驗。")
    listen = _item("語音口令", OK, "繁體中文語音辨識可用") if system[2] else _item(
        "語音口令", WARN, "沒有繁體中文語音辨識，不能用說的開始測驗。",
        f"{LANGUAGE_PATH}，安裝「語音辨識」後重新開機。不安裝也可以用按鈕開始。")
    return [voice, listen]


def _check_results(folder):
    name = "結果資料夾"
    try:
        folder.mkdir(exist_ok=True)
        probe = folder / ".write_test"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return _item(name, FAIL, f"無法寫入 {folder}：{exc}",
                     "把整個程式資料夾搬到桌面或文件這類可以寫入的位置，不要放在 Program Files 或唯讀的壓縮檔裡。")
    return _item(name, OK, str(folder))


def run_checks(results_folder, camera_in_use=False, camera_error=""):
    system = _system()
    return [_check_gpu(system), _check_sdk(), *_check_camera(camera_in_use, camera_error),
            *_check_speech(system), _check_results(results_folder)]


def report_text(checks):
    """給使用者複製後回報問題用的純文字。"""
    lines = [f"Y balance test 環境檢查　{platform.platform()}"]
    for check in checks:
        lines.append(f"[{check['state']}] {check['name']}：{check['detail']}")
        if check["fix"]:
            lines.append(f"　　處理方法：{check['fix']}")
    return "\n".join(lines)
