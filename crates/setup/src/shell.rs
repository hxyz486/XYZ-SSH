use super::{Layout, OWNER, REMOVE, VERSION};
use anyhow::{Context, Result, ensure};
use std::{ffi::OsString, fs, io::ErrorKind, os::windows::ffi::OsStringExt, path::PathBuf};
use windows::{
    Win32::{
        System::Com::{
            CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED, CoCreateInstance, CoInitializeEx,
            CoTaskMemFree, CoUninitialize, IPersistFile,
        },
        UI::{
            Shell::{
                FOLDERID_Desktop, FOLDERID_LocalAppData, FOLDERID_Programs, IShellLinkW,
                KF_FLAG_DEFAULT, SHGetKnownFolderPath, ShellLink,
            },
            WindowsAndMessaging::{
                IDYES, MB_DEFBUTTON2, MB_ICONERROR, MB_ICONINFORMATION, MB_OK, MB_YESNO,
                MessageBoxW,
            },
        },
    },
    core::{GUID, HSTRING, Interface, w},
};
use winreg::{HKCU, RegKey, enums::REG_OPENED_EXISTING_KEY, transaction::Transaction};

const REG_PATH: &str = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\XYZ-SSH-Rust";

pub fn ask(text: &str) -> bool {
    unsafe {
        MessageBoxW(
            None,
            &HSTRING::from(text),
            w!("XYZ-SSH (Rust)"),
            MB_ICONINFORMATION | MB_YESNO | MB_DEFBUTTON2,
        ) == IDYES
    }
}

pub fn info(text: &str) {
    unsafe {
        MessageBoxW(
            None,
            &HSTRING::from(text),
            w!("XYZ-SSH (Rust)"),
            MB_OK | MB_ICONINFORMATION,
        );
    }
}

fn known_folder(id: &GUID) -> Result<PathBuf> {
    // SHGetKnownFolderPath returns a COM-allocated, null-terminated string.
    unsafe {
        let raw = SHGetKnownFolderPath(id, KF_FLAG_DEFAULT, None)?;
        let path = PathBuf::from(OsString::from_wide(raw.as_wide()));
        CoTaskMemFree(Some(raw.0.cast()));
        ensure!(path.is_absolute(), "未能找到当前用户的系统目录。");
        Ok(path)
    }
}

fn with_com(f: impl FnOnce(&Layout) -> Result<()>) -> Result<()> {
    unsafe {
        CoInitializeEx(None, COINIT_APARTMENTTHREADED).ok()?;
    }
    let result = (|| {
        let local = known_folder(&FOLDERID_LocalAppData)?;
        let layout = Layout {
            root: local.join("Programs").join("XYZ-SSH-Rust"),
            settings: local.join("XYZ-SSH-Rust"),
            menu: known_folder(&FOLDERID_Programs)?,
            desktop: known_folder(&FOLDERID_Desktop)?,
            temp: local.join("Temp"),
        };
        f(&layout)
    })();
    unsafe {
        CoUninitialize();
    }
    result
}

pub fn run(action: impl FnOnce(&Layout) -> Result<()>) {
    if let Err(err) = with_com(action) {
        let text = HSTRING::from(format!("{err:#}"));
        unsafe {
            MessageBoxW(None, &text, w!("XYZ-SSH (Rust)"), MB_OK | MB_ICONERROR);
        }
        std::process::exit(1);
    }
}

pub(super) fn make_link(layout: &Layout) -> Result<Vec<u8>> {
    let tmp = tempfile::Builder::new()
        .suffix(".lnk")
        .tempfile_in(&layout.temp)?
        .into_temp_path();
    unsafe {
        let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER)?;
        link.SetPath(&HSTRING::from(layout.app().as_path()))?;
        link.SetWorkingDirectory(&HSTRING::from(layout.root.as_path()))?;
        link.SetIconLocation(&HSTRING::from(layout.root.join("XYZ.ico").as_path()), 0)?;
        link.SetDescription(w!("XYZ-SSH (Rust)"))?;
        let file: IPersistFile = link.cast()?;
        file.Save(&HSTRING::from(tmp.as_os_str()), true)?;
    }
    let contents = fs::read(tmp)?;
    ensure!(!contents.is_empty(), "创建快捷方式失败。");
    Ok(contents)
}

fn ensure_owned(key: &RegKey, layout: &Layout) -> Result<()> {
    ensure!(
        key.get_value::<String, _>("XYZOwner").ok().as_deref() == Some(OWNER)
            && key
                .get_value::<OsString, _>("InstallLocation")
                .ok()
                .as_deref()
                == Some(layout.root.as_os_str()),
        "同名卸载记录不属于当前安装，已停止操作。"
    );
    Ok(())
}

pub(super) fn register(layout: &Layout, size: u32) -> Result<()> {
    let tx = Transaction::new()?;
    let (key, status) = HKCU.create_subkey_transacted(REG_PATH, &tx)?;
    if status == REG_OPENED_EXISTING_KEY {
        ensure_owned(&key, layout)?;
    }
    key.set_value("XYZOwner", &OWNER)?;
    key.set_value("DisplayName", &"XYZ-SSH (Rust)")?;
    key.set_value("DisplayVersion", &VERSION)?;
    key.set_value("InstallLocation", &layout.root.as_os_str())?;
    key.set_value("DisplayIcon", &layout.app().as_os_str())?;
    key.set_value(
        "UninstallString",
        &format!("\"{}\"", layout.root.join(REMOVE).display()),
    )?;
    key.set_value("NoModify", &1u32)?;
    key.set_value("NoRepair", &1u32)?;
    key.set_value("EstimatedSize", &size)?;
    drop(key);
    tx.commit().context("无法写入当前用户的卸载记录")
}

pub(super) fn unregister(layout: &Layout) -> Result<()> {
    let tx = Transaction::new()?;
    match HKCU.open_subkey_transacted(REG_PATH, &tx) {
        Ok(key) => ensure_owned(&key, layout)?,
        Err(err) if err.kind() == ErrorKind::NotFound => return Ok(()),
        Err(err) => return Err(err.into()),
    }
    HKCU.delete_subkey_transacted(REG_PATH, &tx)?;
    tx.commit().context("无法移除当前用户的卸载记录")
}
