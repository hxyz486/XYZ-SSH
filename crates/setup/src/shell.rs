use super::{Layout, MANUAL, OWNER, REMOVE, VERSION, legacy};
use anyhow::{Context, Result, ensure};
use std::{
    ffi::OsString,
    fs,
    io::ErrorKind,
    os::windows::ffi::OsStringExt,
    path::{Path, PathBuf},
};
use windows::{
    Win32::{
        System::Com::{
            CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED, CoCreateInstance, CoInitializeEx,
            CoTaskMemFree, CoUninitialize, IPersistFile, STGM_READ,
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

const REG_PATH: &str = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\XYZ-SSH";

pub fn quiet() -> bool {
    std::env::args_os()
        .nth(1)
        .is_some_and(|s| s.eq_ignore_ascii_case("/S"))
}

/// Accept the registry only for this product. A location is never an uninstall list.
fn registered_root(local: &Path) -> Result<(PathBuf, bool)> {
    let key = match HKCU.open_subkey(REG_PATH) {
        Ok(key) => key,
        Err(e) if e.kind() == ErrorKind::NotFound => {
            return Ok((local.join("Programs").join("XYZ-SSH"), false));
        }
        Err(e) => return Err(e.into()),
    };
    let root = PathBuf::from(key.get_value::<OsString, _>("InstallLocation")?);
    legacy::validate_location(&root)?;
    let old = match key.get_value::<String, _>("XYZOwner") {
        Ok(owner) => {
            ensure!(owner == OWNER, "无法核对现有安装的所有者。");
            false
        }
        Err(e) if e.kind() == ErrorKind::NotFound => {
            ensure!(old_registration(&key, &root), "无法核对旧版安装信息。");
            true
        }
        Err(e) => return Err(e.into()),
    };
    Ok((root, old))
}

fn old_registration(key: &RegKey, root: &Path) -> bool {
    let expected = format!("\"{}\"", root.join("Uninstall.exe").display());
    let get = |name| key.get_value::<String, _>(name).unwrap_or_default();
    get("DisplayName") == "XYZ-SSH"
        && get("DisplayVersion") == "1.0.0"
        && get("Publisher") == "XYZ"
        && get("UninstallString") == expected
        && key
            .get_value::<OsString, _>("InstallLocation")
            .ok()
            .as_deref()
            == Some(root.as_os_str())
}

pub fn ask(text: &str) -> bool {
    unsafe {
        MessageBoxW(
            None,
            &HSTRING::from(text),
            w!("XYZ-SSH"),
            MB_ICONINFORMATION | MB_YESNO | MB_DEFBUTTON2,
        ) == IDYES
    }
}

pub fn info(text: &str) {
    unsafe {
        MessageBoxW(
            None,
            &HSTRING::from(text),
            w!("XYZ-SSH"),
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
        let (root, legacy) = registered_root(&local)?;
        let layout = Layout {
            root,
            legacy,
            settings: local.join("XYZ-SSH-Rust"),
            menu: known_folder(&FOLDERID_Programs)?.join("XYZ-SSH"),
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
        if quiet() {
            eprintln!("{err:#}");
            std::process::exit(1);
        }
        let text = HSTRING::from(format!("{err:#}"));
        unsafe {
            MessageBoxW(None, &text, w!("XYZ-SSH"), MB_OK | MB_ICONERROR);
        }
        std::process::exit(1);
    }
}

pub(super) fn legacy_link(layout: &Layout, path: &Path, manual: bool) -> Result<bool> {
    // Inspect an existing shell link without resolving it or starting its target.
    unsafe {
        let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER)?;
        let saved: IPersistFile = link.cast()?;
        saved.Load(&HSTRING::from(path), STGM_READ)?;
        let mut name = [0u16; 2048];
        let mut arguments = [0u16; 2048];
        link.GetPath(&mut name, std::ptr::null_mut(), 4)?;
        link.GetArguments(&mut arguments)?;
        let text = |values: &[u16]| {
            OsString::from_wide(
                &values[..values.iter().position(|v| *v == 0).unwrap_or(values.len())],
            )
        };
        let target = PathBuf::from(text(&name));
        let args = text(&arguments);
        if manual {
            let expected = format!("\"{}\"", layout.root.join(MANUAL).display());
            let notepad = PathBuf::from(std::env::var_os("SystemRoot").unwrap_or_default())
                .join("System32/notepad.exe");
            Ok(
                (target == notepad && args == std::ffi::OsStr::new(&expected))
                    || (target == layout.root.join(MANUAL) && args.is_empty()),
            )
        } else {
            Ok(target == layout.app() && args.is_empty())
        }
    }
}

pub(super) fn make_link(layout: &Layout, manual: bool) -> Result<Vec<u8>> {
    let tmp = tempfile::Builder::new()
        .suffix(".lnk")
        .tempfile_in(&layout.temp)?
        .into_temp_path();
    unsafe {
        let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER)?;
        let target = if manual {
            layout.root.join(MANUAL)
        } else {
            layout.app()
        };
        link.SetPath(&HSTRING::from(target.as_path()))?;
        link.SetWorkingDirectory(&HSTRING::from(layout.root.as_path()))?;
        link.SetIconLocation(&HSTRING::from(layout.root.join("XYZ.ico").as_path()), 0)?;
        link.SetDescription(if manual {
            w!("XYZ-SSH 使用说明")
        } else {
            w!("XYZ-SSH")
        })?;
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
    if layout.legacy {
        ensure!(
            status == REG_OPENED_EXISTING_KEY
                && old_registration(&key, &layout.root)
                && key
                    .get_raw_value("XYZOwner")
                    .is_err_and(|e| e.kind() == ErrorKind::NotFound),
            "原版卸载信息已经变化，停止升级。"
        );
        match key.delete_value("QuietUninstallString") {
            Ok(()) => (),
            Err(e) if e.kind() == ErrorKind::NotFound => (),
            Err(e) => return Err(e.into()),
        }
    } else if status == REG_OPENED_EXISTING_KEY {
        ensure_owned(&key, layout)?;
    }
    key.set_value("Publisher", &"XYZ")?;
    key.set_value("XYZOwner", &OWNER)?;
    key.set_value("DisplayName", &"XYZ-SSH")?;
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
