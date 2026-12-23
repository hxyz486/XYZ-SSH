//! File-system tests only. Each fixture owns one temporary directory. The real
//! shell, app, registry and known-folder APIs are deliberately never invoked.
use super::*;
use tempfile::{TempDir, tempdir};

pub(super) const ORIGINAL: [&[u8]; 6] = [
    b"app", b"remove", b"license", b"notices", b"icon", b"manual",
];
const UPDATE: [&[u8]; 6] = [
    b"app v2",
    b"remove v2",
    b"license",
    b"notices v2",
    b"icon",
    b"manual v2",
];

pub(super) fn fixture() -> Result<(TempDir, Layout)> {
    let sandbox = tempdir()?;
    let scratch = sandbox.path();
    let layout = Layout {
        root: sandbox.path().join("模拟 用户").join("XYZ-SSH"),
        legacy: false,
        settings: scratch.join("settings"),
        menu: sandbox.path().join("menu"),
        desktop: sandbox.path().join("desktop"),
        temp: sandbox.path().join("temp"),
    };
    for dir in [
        &layout.settings,
        &layout.menu,
        &layout.desktop,
        &layout.temp,
    ] {
        fs::create_dir(dir)?;
    }
    Ok((sandbox, layout))
}

pub(super) fn shortcut(_manual: bool) -> Result<Vec<u8>> {
    Ok(b"link".to_vec())
}
fn ok() -> Result<()> {
    Ok(())
}
pub(super) fn fail() -> Result<()> {
    anyhow::bail!("simulated transaction failure")
}

#[test]
fn update_uninstall_preserves_all_user_files() -> Result<()> {
    let (_sandbox, layout) = fixture()?;
    let config = layout.settings.join("settings.txt");
    fs::write(&config, b"settings")?;
    assert_eq!(layout.install_with(ORIGINAL, shortcut, ok)?, 0);
    let analysis = layout.root.join("分析数据-Rust");
    fs::create_dir(&analysis)?;
    let case = analysis.join("case.txt");
    fs::write(&case, b"archive")?;
    let unrelated = layout.root.join("other.txt");
    fs::write(&unrelated, b"keep")?;
    assert_eq!(layout.install_with(UPDATE, shortcut, ok)?, 0);
    assert_eq!(fs::read(layout.app())?, UPDATE[0]);
    assert_eq!(layout.uninstall_with(ok)?, 0);
    for path in layout.files() {
        assert!(!path.exists());
    }
    assert_eq!(fs::read(case)?, b"archive");
    assert_eq!(fs::read(config)?, b"settings");
    assert_eq!(fs::read(unrelated)?, b"keep");
    assert!(!layout.root.join(MARKER).exists());
    Ok(())
}

#[test]
fn fresh_install_and_update_failure_restore_prior_state() -> Result<()> {
    let (_sandbox, layout) = fixture()?;
    assert!(layout.install_with(ORIGINAL, shortcut, fail).is_err());
    assert_eq!(fs::read_dir(&layout.root)?.count(), 0);
    assert_eq!(fs::read_dir(&layout.menu)?.count(), 0);
    layout.install_with(ORIGINAL, shortcut, ok)?;
    let before = layout.previous()?;
    assert!(layout.install_with(UPDATE, shortcut, fail).is_err());
    assert_eq!(layout.previous()?, before);
    assert_eq!(fs::read(layout.app())?, ORIGINAL[0]);
    assert!(layout.uninstall_with(fail).is_err());
    assert_eq!(layout.previous()?, before);
    assert_eq!(fs::read(layout.app())?, ORIGINAL[0]);
    assert_eq!(layout.uninstall_with(ok)?, 0);
    assert!(!layout.root.exists());
    Ok(())
}

#[test]
fn collisions_and_modified_files_are_not_overwritten_or_removed() -> Result<()> {
    let (_sandbox, layout) = fixture()?;
    fs::create_dir_all(&layout.root)?;
    let file = layout.app();
    fs::write(&file, b"personal")?;
    assert!(layout.install_with(ORIGINAL, shortcut, ok).is_err());
    assert_eq!(fs::read(&file)?, b"personal");
    fs::remove_file(&file)?;
    let desktop = layout.desktop.join(SHORTCUT);
    fs::write(&desktop, b"custom link")?;
    assert_eq!(layout.install_with(ORIGINAL, shortcut, ok)?, 1);
    fs::write(&file, b"custom version")?;
    assert!(layout.install_with(UPDATE, shortcut, ok).is_err());
    assert_eq!(layout.uninstall_with(ok)?, 2);
    assert_eq!(fs::read(file)?, b"custom version");
    assert_eq!(fs::read(desktop)?, b"custom link");
    Ok(())
}

#[test]
fn corrupt_marker_is_never_used_as_a_path_list() -> Result<()> {
    let (_sandbox, layout) = fixture()?;
    layout.install_with(ORIGINAL, shortcut, ok)?;
    let victim = layout.temp.join("keep.txt");
    fs::write(&victim, b"keep")?;
    fs::write(
        layout.root.join(MARKER),
        format!("{OWNER}\n{}", victim.display()),
    )?;
    assert!(layout.uninstall_with(ok).is_err());
    assert!(layout.install_with(UPDATE, shortcut, ok).is_err());
    assert_eq!(fs::read(victim)?, b"keep");
    assert_eq!(fs::read(layout.app())?, ORIGINAL[0]);
    Ok(())
}

#[test]
fn running_image_can_be_moved_out_of_the_installation() -> Result<()> {
    // A copy of this test runner simulates the Windows image lock; it has no
    // production entry point and never looks up the user's installation.
    let exe = std::env::current_exe()?;
    if exe.file_name() == Some(std::ffi::OsStr::new(REMOVE)) {
        let root = exe.parent().unwrap().to_owned();
        let scratch = root.parent().unwrap().parent().unwrap();
        ensure!(scratch.starts_with(std::env::temp_dir()));
        ensure!(scratch.join("test-fixture").is_file());
        let layout = Layout {
            root: root.clone(),
            legacy: false,
            settings: scratch.join("settings"),
            menu: scratch.join("menu"),
            desktop: scratch.join("desktop"),
            temp: scratch.join("temp"),
        };
        std::env::set_current_dir(&layout.temp)?;
        assert_eq!(layout.uninstall_with(ok)?, 0);
        assert!(!root.exists());
        return Ok(());
    }
    let (sandbox, layout) = fixture()?;
    fs::write(sandbox.path().join("test-fixture"), b"simulation")?;
    let binary = fs::read(exe)?;
    let mut data = ORIGINAL;
    data[1] = &binary;
    layout.install_with(data, shortcut, ok)?;
    let status = std::process::Command::new(layout.root.join(REMOVE))
        .args([
            "--exact",
            "tests::running_image_can_be_moved_out_of_the_installation",
        ])
        .current_dir(&layout.root)
        .status()?;
    assert!(status.success());
    assert!(!layout.root.exists());
    Ok(())
}
