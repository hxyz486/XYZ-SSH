//! Rebuild the Windows dependency inventory from the locked Cargo graphs.
//! Only local Cargo registry inputs are read. The report never contains local paths.
use anyhow::{Context, Result, bail, ensure};
use serde::Deserialize;
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt::Write as _,
    fs,
    io::Write as _,
    path::{Path, PathBuf},
    process::Command,
};

const TARGET: &str = "x86_64-pc-windows-msvc";
const TAFFY: &str = include_str!("../extra/taffy-0.16.1-LICENSE");
const CHROMIUM: &str = include_str!("../extra/accesskit-0.24.1-LICENSE.chromium");

#[derive(Deserialize)]
struct Metadata {
    packages: Vec<Package>,
}

#[derive(Deserialize)]
struct Package {
    name: String,
    version: String,
    manifest_path: PathBuf,
    source: Option<String>,
    license: Option<String>,
    license_file: Option<PathBuf>,
    authors: Vec<String>,
}

struct Crate {
    pkg: Package,
    products: BTreeSet<&'static str>,
}

impl Package {
    fn dir(&self) -> &Path {
        self.manifest_path.parent().expect("registry path")
    }
    fn label(&self) -> String {
        format!("{} {}", self.name, self.version)
    }
    fn declared(&self) -> &str {
        self.license.as_deref().unwrap_or("license-file")
    }
    fn source_url(&self) -> String {
        format!("https://crates.io/crates/{}/{}", self.name, self.version)
    }
}

fn metadata(manifest: &Path) -> Result<Metadata> {
    let output = Command::new(env!("CARGO"))
        .args([
            "metadata",
            "--locked",
            "--offline",
            "--format-version",
            "1",
            "--filter-platform",
            TARGET,
            "--manifest-path",
        ])
        .arg(manifest)
        .output()?;
    ensure!(
        output.status.success(),
        "cargo metadata failed for {}: {}",
        manifest.display(),
        String::from_utf8_lossy(&output.stderr)
    );
    Ok(serde_json::from_slice(&output.stdout)?)
}

fn inventory(root: &Path) -> Result<BTreeMap<String, Crate>> {
    let mut map = BTreeMap::new();
    for (file, label) in [
        ("Cargo.toml", "Client"),
        ("crates/setup/Cargo.toml", "Setup"),
        ("crates/cli/Cargo.toml", "CLI"),
    ] {
        let metadata = metadata(&root.join(file))?;
        for pkg in metadata.packages {
            let Some(source) = pkg.source.as_deref() else {
                continue;
            };
            ensure!(
                source == "registry+https://github.com/rust-lang/crates.io-index",
                "Review additional source for {}",
                pkg.label()
            );
            ensure!(
                pkg.license.is_some() || pkg.license_file.is_some(),
                "Missing license for {}",
                pkg.label()
            );
            map.entry(pkg.label())
                .or_insert_with(|| Crate {
                    pkg,
                    products: BTreeSet::new(),
                })
                .products
                .insert(label);
        }
    }
    Ok(map)
}

fn doc_name(name: &str) -> bool {
    let name = name.to_ascii_lowercase();
    if name.ends_with(".svg") || name.ends_with(".rs") {
        return false;
    }
    name.split(['-', '_', '.']).any(|part| {
        matches!(
            part,
            "license"
                | "licence"
                | "licenses"
                | "unlicense"
                | "notice"
                | "notices"
                | "copying"
                | "copyright"
                | "patents"
                | "authors"
                | "ofl"
        )
    })
}

fn docs(dir: &Path, files: &mut BTreeSet<PathBuf>) -> Result<()> {
    for item in fs::read_dir(dir)? {
        let item = item?;
        let ty = item.file_type()?;
        let name = item.file_name().to_string_lossy().to_string();
        if ty.is_dir()
            && !matches!(
                name.as_str(),
                "tests" | "test" | "benches" | "examples" | "target" | ".git"
            )
            && !name.ends_with("-tests")
        {
            docs(&item.path(), files)?;
        } else if ty.is_file() && doc_name(&name) {
            files.insert(item.path());
        }
    }
    Ok(())
}

fn normalized(text: &str) -> String {
    text.trim_start_matches('\u{feff}')
        .replace("\r\n", "\n")
        .trim_end_matches(['\r', '\n'])
        .to_owned()
}

fn read(path: &Path) -> Result<String> {
    let raw = fs::read(path).with_context(|| path.display().to_string())?;
    let text = match std::str::from_utf8(&raw) {
        Ok(s) => normalized(s),
        // The rav1e PATENTS file is Windows-1252 with smart double quotes.
        Err(_) if raw.iter().all(|b| b.is_ascii() || matches!(b, 0x93 | 0x94)) => normalized(
            &raw.iter()
                .map(|&b| match b {
                    0x93 => '“',
                    0x94 => '”',
                    _ => char::from(b),
                })
                .collect::<String>(),
        ),
        Err(_) => bail!("Review non-UTF8 notice: {}", path.display()),
    };
    ensure!(
        !text.is_empty() && !text.contains('\0'),
        "Review empty or binary notice: {}",
        path.display()
    );
    Ok(text)
}

fn authors(pkg: &Package) -> String {
    pkg.authors
        .iter()
        .filter_map(|a| {
            let name = a.split('<').next()?.trim();
            (!name.is_empty()).then_some(name)
        })
        .collect::<Vec<_>>()
        .join(", ")
}

fn credits(pkg: &Package) -> Result<String> {
    let path = pkg.dir().join("src/lib.rs");
    if !path.is_file() {
        return Ok(String::new());
    }
    let text = fs::read_to_string(path)?;
    Ok(text
        .lines()
        .take(50)
        .map(|s| s.trim_start_matches([' ', '/', '*', '!']))
        .filter(|s| s.starts_with("Copyright "))
        .collect::<Vec<_>>()
        .join("\n"))
}

struct Documents {
    texts: Vec<String>,
    ids: BTreeMap<String, usize>,
}

impl Documents {
    fn reference(&mut self, text: &str) -> String {
        let text = normalized(text);
        let idx = *self.ids.entry(text.clone()).or_insert_with(|| {
            self.texts.push(text);
            self.texts.len()
        });
        format!("[L{idx:03}]")
    }
}

fn render(packages: &BTreeMap<String, Crate>) -> Result<String> {
    let find = |name: &str| -> Result<&Package> {
        packages
            .values()
            .find(|p| p.pkg.name == name)
            .map(|p| &p.pkg)
            .with_context(|| format!("Missing {name}"))
    };
    let apache = read(&find("anyhow")?.dir().join("LICENSE-APACHE"))?;
    let i18n = find("rust-i18n")?;
    let i18n_license = read(&i18n.dir().join("LICENSE"))?;
    let mit_body = &i18n_license[i18n_license
        .find("Permission is hereby granted")
        .context("MIT template")?..];
    let icons = find("gpui-kit-assets")?;
    let lucide: serde_json::Value =
        serde_json::from_slice(&fs::read(icons.dir().join("lucide.json"))?)?;
    let lucide_version = lucide["version"].as_str().context("Lucide version")?;
    let mut docs_by_text = Documents {
        texts: vec![],
        ids: BTreeMap::new(),
    };
    let mut out = String::from("XYZ-SSH (Rust)  |  Third-party notices / 第三方许可与声明\n");
    writeln!(out, "\nTarget: {TARGET}")?;
    for product in ["Client", "Setup", "CLI"] {
        writeln!(
            out,
            "{product}: {} crates",
            packages
                .values()
                .filter(|p| p.products.contains(product))
                .count()
        )?;
    }
    writeln!(out, "Total: {} distinct crate versions\n", packages.len())?;
    out.push_str(
        "本清单依据桌面客户端、命令行工具与安装程序各自锁定的 Windows 依赖生成，包括构建依赖。\n\
        组件的授权范围以各自许可证为准。相同文本只列一次，按方括号内的编号查阅。\n\
        上游包未附单独许可文件时，清单注明补充文本的来源。\n\n\
        Generated from the three locked Windows dependency graphs, including build dependencies.\n\
        License expressions are reproduced as declared in Cargo metadata. Each component retains\n\
        its own terms. Identical texts are printed once and referenced by number. Extra sources\n\
        or standard license texts are labeled when absent from the published crate.\n\n",
    );
    writeln!(
        out,
        "Lucide {lucide_version}  |  ISC, with Feather-derived icons under MIT"
    )?;
    writeln!(
        out,
        "  Bundled by {}. See LICENSE-LUCIDE {}.",
        icons.label(),
        docs_by_text.reference(&read(&icons.dir().join("LICENSE-LUCIDE"))?)
    )?;
    writeln!(
        out,
        "  https://github.com/lucide-icons/lucide/tree/{lucide_version}\n"
    )?;
    out.push_str("DEPENDENCY INDEX / 依赖索引\n===========================\n");
    for Crate { pkg, products } in packages.values() {
        writeln!(
            out,
            "\n{}  |  {}  |  {}",
            pkg.label(),
            pkg.declared(),
            products.iter().copied().collect::<Vec<_>>().join(", ")
        )?;
        writeln!(out, "  {}", pkg.source_url())?;
        let mut files = BTreeSet::new();
        docs(pkg.dir(), &mut files)?;
        if let Some(name) = &pkg.license_file {
            let path = pkg.dir().join(name);
            ensure!(
                path.canonicalize()?.starts_with(pkg.dir().canonicalize()?),
                "External license path"
            );
            files.insert(path);
        }
        let mut covers_primary = false;
        for path in files {
            let leaf = path
                .strip_prefix(pkg.dir())?
                .to_str()
                .context("Non-UTF8 path")?
                .replace('\\', "/");
            let id = docs_by_text.reference(&read(&path)?);
            if !leaf.contains('/') && leaf != "LICENSE-LUCIDE" {
                covers_primary = true;
            }
            writeln!(out, "  {id} {leaf}")?;
        }
        if pkg.name == "accesskit" && pkg.version == "0.24.1" {
            writeln!(
                out,
                "  {} LICENSE.chromium (upstream revision)",
                docs_by_text.reference(CHROMIUM)
            )?;
            out.push_str("  https://github.com/AccessKit/accesskit/blob/a55d3e1a18bb9ef0e4bccc9083fb13c3e0ad8969/LICENSE.chromium\n");
        }
        if covers_primary {
            continue;
        }
        let credits = credits(pkg)?;
        if !credits.is_empty() {
            writeln!(
                out,
                "  From src/lib.rs\n  {}",
                credits.replace('\n', "\n  ")
            )?;
        }
        let authors = authors(pkg);
        if !authors.is_empty() {
            writeln!(out, "  Cargo authors: {authors}")?;
        }
        if pkg.declared().contains("Apache-2.0") {
            writeln!(
                out,
                "  {} Standard Apache License 2.0",
                docs_by_text.reference(&apache)
            )?;
        } else if pkg.name.starts_with("rust-i18n-") && pkg.version == i18n.version {
            writeln!(
                out,
                "  {} Shared upstream license from {}",
                docs_by_text.reference(&i18n_license),
                i18n.label()
            )?;
        } else if pkg.name == "taffy" && pkg.version == "0.16.1" {
            writeln!(
                out,
                "  {} LICENSE (upstream revision)",
                docs_by_text.reference(TAFFY)
            )?;
            out.push_str("  https://github.com/DioxusLabs/taffy/blob/d0ab9cf7344d702d2d24774d31e5237bde989c14/LICENSE\n");
        } else if pkg.name == "seahash" && pkg.version == "4.1.0" && pkg.declared() == "MIT" {
            writeln!(
                out,
                "  {} Standard MIT text; attribution from the published Cargo manifest.",
                docs_by_text.reference(mit_body)
            )?;
        } else {
            bail!("Review missing primary license for {}", pkg.label());
        }
    }
    writeln!(
        out,
        "\nLICENSE TEXTS AND NOTICES / 许可文本与声明\n=========================================="
    )?;
    for (i, text) in docs_by_text.texts.iter().enumerate() {
        writeln!(out, "\n[L{:03}]\n{}\n{}", i + 1, "-".repeat(72), text)?;
    }
    Ok(out)
}

fn main() -> Result<()> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap();
    let packages = inventory(root)?;
    let text = render(&packages)?;
    let output = root.join("THIRD_PARTY.txt");
    if std::env::args().skip(1).any(|a| a == "--check") {
        ensure!(
            read(&output)? == normalized(&text),
            "THIRD_PARTY.txt is out of date"
        );
    } else {
        let mut tmp = tempfile::NamedTempFile::new_in(root)?;
        tmp.write_all(text.as_bytes())?;
        tmp.as_file().sync_all()?;
        tmp.persist(output)?;
    }
    println!(
        "THIRD_PARTY.txt  {} crates, {} bytes",
        packages.len(),
        text.len()
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn notice_files_only() {
        for n in [
            "LICENSE-LUCIDE",
            "NOTICE",
            "COPYING",
            "THIRD_PARTY_NOTICES.md",
            "LICENSE-THIRD-PARTY",
        ] {
            assert!(doc_name(n));
        }
        assert!(!doc_name("copyright.svg"));
        assert!(!doc_name("license.rs"));
    }
    #[test]
    fn references_are_stable_across_line_endings() {
        let mut docs = Documents {
            texts: vec![],
            ids: BTreeMap::new(),
        };
        assert_eq!(docs.reference("A\nB"), docs.reference("A\r\nB\r\n"));
        assert_eq!(docs.texts.len(), 1);
    }
}
