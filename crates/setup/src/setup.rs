#![windows_subsystem = "windows"]
use anyhow::Context;
use xyz_setup::{VERSION, ask, quiet, run};

// Build the ordinary client and uninstaller first. No runtime download is needed.
#[cfg(not(test))]
const PAYLOAD: [&[u8]; 6] = [
    include_bytes!(env!("XYZ_SSH_EXE")),
    include_bytes!(env!("XYZ_SSH_UNINSTALLER")),
    include_bytes!("../../../LICENSE"),
    include_bytes!(env!("XYZ_SSH_NOTICES")),
    include_bytes!("../../../assets/XYZ.ico"),
    include_bytes!("../../../XYZ-SSH 使用说明.md"),
];
#[cfg(not(test))]
const _: () = {
    assert!(PAYLOAD[0].len() > 2 && PAYLOAD[0][0] == b'M' && PAYLOAD[0][1] == b'Z');
    assert!(PAYLOAD[1].len() > 2 && PAYLOAD[1][0] == b'M' && PAYLOAD[1][1] == b'Z');
    assert!(
        !PAYLOAD[2].is_empty()
            && !PAYLOAD[3].is_empty()
            && !PAYLOAD[4].is_empty()
            && !PAYLOAD[5].is_empty()
    );
};
#[cfg(test)]
const PAYLOAD: [&[u8]; 6] = [b""; 6];

fn main() {
    run(|layout| {
        let upgrade = if layout.legacy {
            "将原地替换程序，在安装目录旁备份旧程序。旧连接和历史归档留在原处，不自动导入。"
        } else {
            "将为当前用户安装或更新程序，保留分析数据和个人设置。"
        };
        if !quiet()
            && !ask(&format!(
                "XYZ-SSH {VERSION}  ·  Rust\n\n{}\n\n{upgrade}\n请先关闭正在运行的 XYZ-SSH。\n\n现在安装吗？",
                layout.root.display()
            ))
        {
            return Ok(());
        }
        let (kept, backup) = layout.install(PAYLOAD)?;
        if quiet() {
            if let Some(path) = backup {
                println!("旧版备份 {}", path.display());
            }
            return Ok(());
        }
        let mut note = String::new();
        if kept > 0 {
            note.push_str("\n已保留同名的自定义快捷方式。");
        }
        if let Some(path) = backup {
            note.push_str(&format!("\n旧版已备份到\n{}", path.display()));
        }
        if ask(&format!("安装完成。{note}\n\n现在启动 XYZ-SSH 吗？")) {
            std::process::Command::new(layout.app())
                .current_dir(&layout.root)
                .spawn()
                .context("安装已完成，但程序未能启动")?;
        }
        Ok(())
    });
}
