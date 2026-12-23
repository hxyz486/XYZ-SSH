#![windows_subsystem = "windows"]
use anyhow::Context;
use xyz_setup::{VERSION, ask, run};

// Compile the uninstaller first. Neither executable needs a sidecar at run time.
#[cfg(not(test))]
const PAYLOAD: [&[u8]; 5] = [
    include_bytes!(env!("XYZ_SSH_EXE")),
    include_bytes!(env!("XYZ_SSH_UNINSTALLER")),
    include_bytes!("../../../LICENSE"),
    include_bytes!(env!("XYZ_SSH_NOTICES")),
    include_bytes!("../../../assets/XYZ.ico"),
];
#[cfg(not(test))]
const _: () = {
    assert!(PAYLOAD[0].len() > 2 && PAYLOAD[0][0] == b'M' && PAYLOAD[0][1] == b'Z');
    assert!(PAYLOAD[1].len() > 2 && PAYLOAD[1][0] == b'M' && PAYLOAD[1][1] == b'Z');
    assert!(!PAYLOAD[2].is_empty() && !PAYLOAD[3].is_empty() && !PAYLOAD[4].is_empty());
};
#[cfg(test)]
const PAYLOAD: [&[u8]; 5] = [b""; 5];

fn main() {
    run(|layout| {
        if !ask(&format!(
            "将为当前用户安装 XYZ-SSH (Rust) {VERSION}。\n\n安装位置\n{}\n\n程序会在桌面和开始菜单创建快捷方式，可从 Windows「已安装的应用」卸载。\n\n旧版和个人数据将保留。请先关闭正在运行的 Rust 版。\n\n现在安装吗？",
            layout.root.display()
        )) {
            return Ok(());
        }
        let kept = layout.install(PAYLOAD)?;
        let note = if kept == 0 {
            ""
        } else {
            "\n已保留同名的现有快捷方式。"
        };
        if ask(&format!("安装完成。{note}\n\n现在启动 XYZ-SSH (Rust) 吗？")) {
            std::process::Command::new(layout.app())
                .current_dir(&layout.root)
                .spawn()
                .context("安装已完成，但程序未能启动")?;
        }
        Ok(())
    });
}
