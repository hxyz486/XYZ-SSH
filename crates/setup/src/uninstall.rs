#![windows_subsystem = "windows"]
use xyz_setup::{ask, info, run};

fn main() {
    run(|layout| {
        if !ask(&format!(
            "卸载当前用户的 XYZ-SSH (Rust) 吗？\n\n将移除安装文件和本程序创建的快捷方式。请先关闭程序。\n\n分析数据和个人配置将保留在以下位置\n{}\n{}",
            layout.root.join("分析数据").display(),
            layout.settings.display()
        )) {
            return Ok(());
        }
        let kept = layout.uninstall()?;
        if kept == 0 {
            info("卸载完成。已保留分析数据和个人配置。");
        } else {
            info(&format!(
                "卸载完成。已保留分析数据、个人配置和 {kept} 个发生变化的文件。"
            ));
        }
        Ok(())
    });
}
