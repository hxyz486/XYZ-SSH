use std::{
    env, fs,
    path::{Path, PathBuf},
};

fn payload(key: &str, default: PathBuf) {
    println!("cargo:rerun-if-env-changed={key}");
    let path = env::var_os(key).map(PathBuf::from).unwrap_or(default);
    // include_bytes! registers the input in dep-info only for the installer.
    // Watching the uninstaller from build.rs would make that bin rebuild itself.
    let path = std::path::absolute(path).expect("invalid payload path");
    println!("cargo:rustc-env={key}={}", path.display());
}

fn main() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap();
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    payload("XYZ_SSH_EXE", root.join("target/release/XYZ-SSH.exe"));
    payload("XYZ_SSH_NOTICES", root.join("THIRD_PARTY.txt"));
    payload(
        "XYZ_SSH_UNINSTALLER",
        out.ancestors()
            .find(|dir| dir.file_name() == Some(std::ffi::OsStr::new("build")))
            .and_then(Path::parent)
            .expect("Cargo profile directory")
            .join("XYZ-SSH-Uninstall.exe"),
    );

    println!("cargo:rerun-if-changed=../../assets/XYZ.ico");
    println!("cargo:rerun-if-changed=setup.manifest");
    println!("cargo:rerun-if-changed=build.rs");
    let version = env!("CARGO_PKG_VERSION");
    let numbers = format!(
        "{},{},{},0",
        env!("CARGO_PKG_VERSION_MAJOR"),
        env!("CARGO_PKG_VERSION_MINOR"),
        env!("CARGO_PKG_VERSION_PATCH")
    );
    for kind in ["Setup", "Uninstall"] {
        let name = format!("XYZ-SSH-{kind}");
        let rc = out.join(format!("{name}.rc"));
        let icon = root
            .join("assets/XYZ.ico")
            .display()
            .to_string()
            .replace('\\', "/");
        let manifest = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("setup.manifest")
            .display()
            .to_string()
            .replace('\\', "/");
        fs::write(
            &rc,
            format!(
                r#"
1 ICON "{icon}"
1 24 "{manifest}"
1 VERSIONINFO
 FILEVERSION {numbers}
 PRODUCTVERSION {numbers}
 FILEOS 0x40004
 FILETYPE 1
 BEGIN
   BLOCK "StringFileInfo"
   BEGIN
     BLOCK "040904B0"
     BEGIN
       VALUE "FileDescription", "XYZ-SSH (Rust) {kind}\0"
       VALUE "FileVersion", "{version}\0"
       VALUE "ProductName", "XYZ-SSH (Rust)\0"
       VALUE "ProductVersion", "{version}\0"
       VALUE "OriginalFilename", "{name}.exe\0"
     END
   END
   BLOCK "VarFileInfo"
   BEGIN
     VALUE "Translation", 0x0409, 1200
   END
 END
"#
            ),
        )
        .expect("write resource");
        embed_resource::compile_for(rc, [&name], embed_resource::NONE)
            .manifest_required()
            .expect("embed Windows installer resources");
    }
}
